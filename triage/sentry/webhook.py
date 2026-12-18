"""Sentry 웹훅 수신 엔드포인트.

이전에 받은 알림인지 먼저 확인하고, 새 알림이면 원본 커밋과 Slack 장애 알림을 동시에 시작한다.
응답은 커밋 결과만 기다린다.
Slack 전송은 app.state.slack_tasks에 참조를 두고 백그라운드에서 끝낸다.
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
    STORE_FAILED,
    WEBHOOK_IGNORED,
    WEBHOOK_RECEIVED,
    get_logger,
)
from triage.sentry.payload import parse
from triage.sentry.signature import SIGNATURE_HEADER, verify
from triage.slack import AlertSummary, build_summary, send_alert, send_store_failure

router = APIRouter()
log = get_logger(__name__)


def _spawn_slack_task(app: FastAPI, coro: Coroutine[Any, Any, Any]) -> asyncio.Task:
    # 이벤트 루프는 태스크를 약한 참조로만 들고 있어서, 참조를 두지 않으면 끝나기 전에 GC될 수 있다
    task = asyncio.create_task(coro)
    tasks: set[asyncio.Task] = app.state.slack_tasks
    tasks.add(task)
    task.add_done_callback(tasks.discard)
    return task


async def _send_store_failure_after(
    alert_task: asyncio.Task, summary: AlertSummary, webhook_url: str
) -> None:
    # 장애 알림이 실제로 나간 경우에만, 그 뒤에 이어서 보낸다
    if await alert_task:
        await send_store_failure(summary, webhook_url)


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
        webhook_url = settings.slack_webhook_url
        summary: AlertSummary | None = None
        alert_task: asyncio.Task | None = None

        def start_alert() -> None:
            nonlocal summary, alert_task
            if webhook_url:
                summary = build_summary(raw, settings.sentry_rules)
                alert_task = _spawn_slack_task(app, send_alert(summary, webhook_url))

        def store_failed(e: DatabaseUnavailable) -> Response:
            log.error(STORE_FAILED, error=str(e))
            if alert_task is not None and summary is not None:
                _spawn_slack_task(app, _send_store_failure_after(alert_task, summary, webhook_url))
            return Response(status_code=503)

        # Sentry 재전송이면 Slack을 다시 보내지 않는다
        try:
            seen = await db.alert_exists(parsed)
        except DatabaseUnavailable as e:
            # 확인조차 못 하면 저장도 못 한다. 알림은 보내고 저장 실패를 이어 알린다
            start_alert()
            return store_failed(e)
        if seen:
            log.info(WEBHOOK_RECEIVED, duplicate=True, error_code=parsed.error_code)
            return Response(status_code=200)

        start_alert()
        try:
            stored = await db.insert_raw_alert(raw, parsed)
        except DatabaseUnavailable as e:
            return store_failed(e)

        # 새로 저장했든 중복이든 200
        log.info(WEBHOOK_RECEIVED, duplicate=not stored, error_code=parsed.error_code)
        return Response(status_code=200)
