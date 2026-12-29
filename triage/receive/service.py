"""1단계 수신 흐름.

이전에 받은 알림인지 먼저 확인하고, 새 알림이면 원본 커밋과 Slack 부모 알림을 동시에 시작한다.
호출한 쪽은 커밋 결과만 기다린다.
Slack 전송과 커밋 뒤 후속 처리(slack_ts 저장, 진행 답글)는 tasks에 참조를 두고 백그라운드에서 끝낸다.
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
from triage.storage.raw_alert import alert_exists, insert_raw_alert, set_slack_ts

log = get_logger(__name__)


def _spawn_slack_task(tasks: set[asyncio.Task], coro: Coroutine[Any, Any, Any]) -> asyncio.Task:
    # 이벤트 루프는 태스크를 약한 참조로만 들고 있어서, 참조를 두지 않으면 끝나기 전에 GC될 수 있다
    task = asyncio.create_task(coro)
    tasks.add(task)
    task.add_done_callback(tasks.discard)
    return task


async def _report_store_result(
    alert_task: asyncio.Task,
    slack: SlackClient,
    summary: AlertSummary,
    db: Database,
    raw_alert_id: int | None,
    store_error: str | None,
) -> None:
    """부모 알림이 나간 뒤 저장했으면 부모 ts를 raw_alert에 두고, 저장에 실패했으면 실패 답글을 단다."""
    parent_ts: str | None = await alert_task
    if parent_ts is None:
        log.info(SLACK_SKIPPED, reason="no_parent_ts")
        return
    if store_error is not None:
        # 행이 없으니 slack_ts는 저장하지 않는다
        await slack.post_progress(parent_ts, summary, store_failed_reply(store_error))
        return
    # raw_alert_id가 없으면 동시에 온 같은 알림이 먼저 저장한 경우다. 그 행의 slack_ts는 그 요청이 채운다
    if raw_alert_id is not None:
        try:
            await set_slack_ts(db, raw_alert_id, parent_ts)
        except DatabaseUnavailable as e:
            log.warning(SLACK_TS_SAVE_FAILED, error=str(e))
    # 저장 성공은 답글을 달지 않는다. [1/4] 받기 완료 답글은 받기 묶음(근거 수집까지)이 끝날 때 단다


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
    summary: AlertSummary | None = None
    alert_task: asyncio.Task | None = None

    def start_alert() -> None:
        nonlocal summary, alert_task
        if slack.enabled:
            summary = build_summary(raw, settings.sentry_rules)
            alert_task = _spawn_slack_task(tasks, slack.post_alert(summary))

    def report(raw_alert_id: int | None, store_error: str | None) -> None:
        if alert_task is not None and summary is not None:
            _spawn_slack_task(tasks, _report_store_result(alert_task, slack, summary, db, raw_alert_id, store_error))

    def store_failed(e: DatabaseUnavailable) -> bool:
        log.error(STORE_FAILED, error=str(e))
        report(None, str(e))
        return False

    # Sentry 재전송이면 Slack을 다시 보내지 않는다
    try:
        seen = await alert_exists(db, SOURCE, parsed.source_project, parsed.event_id, parsed.trigger_kind)
    except DatabaseUnavailable as e:
        # 확인조차 못 하면 저장도 못 한다. 알림은 보내고 저장 실패를 스레드에 남긴다
        start_alert()
        return store_failed(e)
    if seen:
        log.info(WEBHOOK_RECEIVED, duplicate=True, error_code=parsed.error_code)
        return True

    start_alert()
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
        return store_failed(e)
    report(raw_alert_id, None)

    # 새로 저장했든 중복이든 받아들인다
    log.info(WEBHOOK_RECEIVED, duplicate=raw_alert_id is None, error_code=parsed.error_code)
    return True
