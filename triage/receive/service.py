"""1단계 수신 흐름.

원본을 먼저 저장하고, 새로 저장했을 때만 Slack 부모 알림을 보낸다.
중복은 raw_alert 고유 제약으로만 판정한다. 응답 전 DB 작업은 저장 하나다.
저장에 실패하면 중복을 가릴 수 없으므로 부모 알림을 보내고 저장 실패 답글을 단다.
Slack 전송과 후속 처리(slack_ts 저장, 답글)는 tasks에 참조를 두고 백그라운드에서 끝낸다. 호출한 쪽은 기다리지 않는다.
HTTP는 모른다. 응답 코드는 router.py가 정한다.
"""

import asyncio
from collections.abc import Coroutine
from typing import Any

from triage.core.alert import AlertSummary
from triage.core.config import Settings
from triage.core.log import (
    SLACK_SKIPPED,
    SLACK_TS_SAVE_FAILED,
    STORE_FAILED,
    WEBHOOK_RECEIVED,
    get_logger,
)
from triage.notify.slack.client import SlackClient
from triage.notify.slack.message import store_failed_reply
from triage.sentry.payload import SOURCE, Parsed
from triage.sentry.summary import build_summary
from triage.storage.database import Database, DatabaseUnavailable
from triage.storage.raw_alert import insert_raw_alert, set_slack_ts

log = get_logger(__name__)


def _spawn_slack_task(tasks: set[asyncio.Task], coro: Coroutine[Any, Any, Any]) -> asyncio.Task:
    # 이벤트 루프는 태스크를 약한 참조로만 들고 있어서, 참조를 두지 않으면 끝나기 전에 GC될 수 있다
    task = asyncio.create_task(coro)
    tasks.add(task)
    task.add_done_callback(tasks.discard)
    return task


async def _alert_stored(slack: SlackClient, summary: AlertSummary, db: Database, raw_alert_id: int) -> None:
    """새로 저장한 알림의 부모 알림을 보내고 ts를 raw_alert에 둔다. 나중 단계가 그 스레드에 답글을 단다."""
    parent_ts = await slack.post_alert(summary)
    if parent_ts is None:
        log.info(SLACK_SKIPPED, reason="no_parent_ts")
        return
    try:
        await set_slack_ts(db, raw_alert_id, parent_ts)
    except DatabaseUnavailable as e:
        log.warning(SLACK_TS_SAVE_FAILED, error=str(e))
    # 저장 성공은 답글을 달지 않는다. [1/4] 받기 완료 답글은 받기 묶음(근거 수집까지)이 끝날 때 단다


async def _alert_store_failed(slack: SlackClient, summary: AlertSummary, error: DatabaseUnavailable) -> None:
    """저장하지 못한 알림의 부모 알림을 보내고 저장 실패 답글을 단다. 행이 없을 수 있어 slack_ts는 저장하지 않는다."""
    parent_ts = await slack.post_alert(summary)
    if parent_ts is None:
        log.info(SLACK_SKIPPED, reason="no_parent_ts")
        return
    await slack.post_progress(parent_ts, summary, store_failed_reply(str(error), outcome_unknown=error.outcome_unknown))


async def receive_alert(
    raw: bytes,
    parsed: Parsed,
    *,
    settings: Settings,
    db: Database,
    tasks: set[asyncio.Task],
) -> bool:
    """받아들인 알림을 저장하고 부모 알림을 보낸다. 저장했거나 이미 받은 알림이면 True, 저장하지 못했으면 False."""
    slack = SlackClient(settings.slack_bot_token, settings.slack_channel_id)
    try:
        raw_alert_id = await insert_raw_alert(
            db,
            SOURCE,
            parsed.source_project,
            parsed.event_id,
            parsed.trigger_kind,
            raw,
            parsed.error_code,
        )
    except DatabaseUnavailable as e:
        log.error(STORE_FAILED, error=str(e))
        # 중복인지 알 수 없어도 장애를 놓치지 않도록 알린다
        if slack.enabled:
            _spawn_slack_task(tasks, _alert_store_failed(slack, build_summary(raw, settings.sentry_rules), e))
        return False

    # 중복(None)이면 먼저 저장한 요청이 이미 알렸다
    if raw_alert_id is not None and slack.enabled:
        _spawn_slack_task(tasks, _alert_stored(slack, build_summary(raw, settings.sentry_rules), db, raw_alert_id))
    log.info(WEBHOOK_RECEIVED, duplicate=raw_alert_id is None, error_code=parsed.error_code)
    return True
