"""Sentry 웹훅 수신 엔드포인트. HTTP만 맡는다.

서명이 틀리면 401, 처리 대상이 아니면 200으로 끝낸다. 받아들인 알림은 service.py에 넘기고,
저장했거나 이미 받은 알림이면 200, 저장하지 못했으면 503을 돌려준다.
"""

from fastapi import APIRouter, FastAPI, Request, Response
from structlog.contextvars import bound_contextvars

from triage.core.config import Settings
from triage.core.log import SIGNATURE_FAILED, WEBHOOK_IGNORED, get_logger
from triage.receive.service import receive_alert
from triage.sentry.payload import parse
from triage.sentry.signature import SIGNATURE_HEADER, verify
from triage.storage.database import Database

router = APIRouter()
log = get_logger(__name__)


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
        accepted = await receive_alert(raw, parsed, settings=settings, db=db, tasks=app.state.slack_tasks)
    return Response(status_code=200 if accepted else 503)
