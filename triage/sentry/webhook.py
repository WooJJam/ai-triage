"""Sentry 웹훅 수신 엔드포인트.

이전에 받은 알림인지 먼저 확인하고, 새 알림이면 원본 커밋과 Slack 부모 알림을 동시에 시작한다.
응답은 커밋 결과만 기다린다.
Slack 전송과 커밋 뒤 후속 처리(slack_ts 저장, 진행 답글)는 app.state.slack_tasks에 참조를 두고 백그라운드에서 끝낸다.
"""

import asyncio
from collections.abc import Coroutine
from typing import Any

from fastapi import APIRouter, FastAPI, Request, Response
from structlog.contextvars import bound_contextvars

from triage.config import Settings
from triage.db import Database, DatabaseUnavailable
from triage.log import (
    SIGNATURE_FAILED,
    SLACK_SKIPPED,
    SLACK_TS_SAVE_FAILED,
    STORE_FAILED,
    WEBHOOK_IGNORED,
    WEBHOOK_RECEIVED,
    get_logger,
)
from triage.sentry.payload import parse
from triage.sentry.signature import SIGNATURE_HEADER, verify
from triage.slack import AlertSummary, Outcome, SlackClient, Stage, build_summary

router = APIRouter()
log = get_logger(__name__)


def _spawn_slack_task(app: FastAPI, coro: Coroutine[Any, Any, Any]) -> asyncio.Task:
    # 이벤트 루프는 태스크를 약한 참조로만 들고 있어서, 참조를 두지 않으면 끝나기 전에 GC될 수 있다
    task = asyncio.create_task(coro)
    tasks: set[asyncio.Task] = app.state.slack_tasks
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
    """부모 알림이 나간 뒤 커밋 결과를 스레드 답글로 남긴다. 저장했으면 부모 ts를 raw_alert에 둔다."""
    parent_ts: str | None = await alert_task
    if parent_ts is None:
        log.info(SLACK_SKIPPED, reason="no_parent_ts")
        return
    if store_error is not None:
        # 행이 없으니 slack_ts는 저장하지 않는다
        detail = f"원본 저장 실패({store_error}), 자동 분석 시작 안 함"
        await slack.post_progress(parent_ts, summary, Stage.RECEIVE, Outcome.FAILED, detail)
        return
    # raw_alert_id가 없으면 동시에 온 같은 알림이 먼저 저장한 경우다. 그 행의 slack_ts는 그 요청이 채운다
    if raw_alert_id is not None:
        try:
            await db.set_slack_ts(raw_alert_id, parent_ts)
        except DatabaseUnavailable as e:
            log.warning(SLACK_TS_SAVE_FAILED, error=str(e))
    await slack.post_progress(parent_ts, summary, Stage.RECEIVE, Outcome.IN_PROGRESS, "원본 저장 완료")


@router.post("/webhooks/sentry")
async def receive(request: Request) -> Response:
    app: FastAPI = request.app
    settings: Settings = app.state.settings
    db: Database = app.state.db
    request_id = request.headers.get("Request-ID")

    # 서명은 원시 본문 바이트로 계산해야 한다
    raw = await request.body()
    header_value = request.headers.get(SIGNATURE_HEADER)
    if not verify(settings.sentry_client_secret, raw, header_value):
        log.warning(SIGNATURE_FAILED, request_id=request_id, header_present=header_value is not None)
        return Response(status_code=401)

    parsed = parse(
        raw,
        request.headers,
        allowed_projects=settings.sentry_allowed_projects,
        rules=settings.sentry_rules,
    )
    if parsed.decision == "ignore":
        log.info(
            WEBHOOK_IGNORED,
            request_id=request_id,
            reason=parsed.reason,
            source_project=parsed.source_project,
            event_id=parsed.event_id,
        )
        return Response(status_code=200)

    # 백그라운드 Slack 태스크도 생성 시점의 컨텍스트를 복사하므로 slack_failed 로그에 같은 식별자가 붙는다
    with bound_contextvars(
        request_id=request_id,
        source_project=parsed.source_project,
        event_id=parsed.event_id,
        issue_id=parsed.issue_id,
        trigger_kind=parsed.trigger_kind,
    ):
        slack = SlackClient(settings.slack_bot_token, settings.slack_channel_id)
        summary: AlertSummary | None = None
        alert_task: asyncio.Task | None = None

        def start_alert() -> None:
            nonlocal summary, alert_task
            if slack.enabled:
                summary = build_summary(raw, settings.sentry_rules)
                alert_task = _spawn_slack_task(app, slack.post_alert(summary))

        def report(raw_alert_id: int | None, store_error: str | None) -> None:
            if alert_task is not None and summary is not None:
                _spawn_slack_task(
                    app, _report_store_result(alert_task, slack, summary, db, raw_alert_id, store_error)
                )

        def store_failed(e: DatabaseUnavailable) -> Response:
            log.error(STORE_FAILED, error=str(e))
            report(None, str(e))
            return Response(status_code=503)

        # Sentry 재전송이면 Slack을 다시 보내지 않는다
        try:
            seen = await db.alert_exists(parsed)
        except DatabaseUnavailable as e:
            # 확인조차 못 하면 저장도 못 한다. 알림은 보내고 저장 실패를 스레드에 남긴다
            start_alert()
            return store_failed(e)
        if seen:
            log.info(WEBHOOK_RECEIVED, duplicate=True, error_code=parsed.error_code)
            return Response(status_code=200)

        start_alert()
        try:
            raw_alert_id = await db.insert_raw_alert(raw, parsed)
        except DatabaseUnavailable as e:
            return store_failed(e)
        report(raw_alert_id, None)

        # 새로 저장했든 중복이든 200
        log.info(WEBHOOK_RECEIVED, duplicate=raw_alert_id is None, error_code=parsed.error_code)
        return Response(status_code=200)
