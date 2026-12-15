"""Sentry 웹훅 수신 엔드포인트."""

from fastapi import APIRouter, Request, Response

from triage.config import Settings
from triage.db import Database, DatabaseUnavailable
from triage.sentry.payload import parse
from triage.sentry.signature import SIGNATURE_HEADER, verify

router = APIRouter()


@router.post("/webhooks/sentry")
async def receive(request: Request) -> Response:
    settings: Settings = request.app.state.settings
    db: Database = request.app.state.db

    # 서명은 원시 본문 바이트로 계산해야 한다
    raw = await request.body()
    if not verify(settings.sentry_client_secret, raw, request.headers.get(SIGNATURE_HEADER)):
        return Response(status_code=401)

    parsed = parse(
        raw,
        request.headers,
        allowed_projects=settings.sentry_allowed_projects,
        rules=settings.sentry_rules,
    )
    if parsed.decision == "ignore":
        return Response(status_code=200)

    try:
        await db.insert_raw_alert(raw, parsed)
    except DatabaseUnavailable:
        return Response(status_code=503)
    # 새로 저장했든 중복이든 200
    return Response(status_code=200)
