import asyncio
import json
import os
import socket
import time
from dataclasses import replace

import asyncpg
import httpx
import pytest

from tests.conftest import ROOT, SAMPLE_NAMES, load_sample
from triage import slack as slack_module
from triage.config import Settings
from triage.log import (
    SIGNATURE_FAILED,
    SLACK_FAILED,
    STORE_FAILED,
    WEBHOOK_IGNORED,
    WEBHOOK_RECEIVED,
)
from triage.main import create_app
from triage.sentry import webhook as webhook_module
from triage.sentry.signature import SIGNATURE_HEADER, compute

BASE_URL = os.environ.get("TEST_DATABASE_URL", "postgresql://triage:triage@localhost:15432/triage")
# 실데이터(public.raw_alert)를 건드리지 않도록 테스트 전용 스키마를 쓴다.
# asyncpg는 DSN의 알 수 없는 쿼리 파라미터를 서버 설정으로 넘긴다
TEST_SCHEMA = "triage_test"
DATABASE_URL = f"{BASE_URL}?search_path={TEST_SCHEMA}"
ALLOWED_PROJECT = "4512530460049408"


@pytest.fixture
async def conn():
    try:
        c = await asyncpg.connect(BASE_URL, timeout=2)
    except (OSError, asyncpg.PostgresError) as e:
        pytest.skip(f"postgres 연결 불가: {type(e).__name__}")
    await c.execute(f"DROP SCHEMA IF EXISTS {TEST_SCHEMA} CASCADE; CREATE SCHEMA {TEST_SCHEMA}")
    await c.execute(f"SET search_path TO {TEST_SCHEMA}")
    await c.execute((ROOT / "db" / "init" / "001_raw_alert.sql").read_text())
    yield c
    await c.close()


@pytest.fixture
def settings(sentry_secret) -> Settings:
    return Settings(
        sentry_client_secret=sentry_secret,
        sentry_allowed_projects=frozenset({ALLOWED_PROJECT}),
        sentry_rules={"ai-triage-new": "new", "ai-triage-regression": "regression"},
        database_url=DATABASE_URL,
    )


async def _client(app):
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://test")


async def _post(settings: Settings, raw: bytes, headers: dict, times: int = 1) -> list[httpx.Response]:
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with await _client(app) as client:
            return [await client.post("/webhooks/sentry", content=raw, headers=headers) for _ in range(times)]


@pytest.mark.parametrize("name", SAMPLE_NAMES)
async def test_sample_saved(conn, settings, name):
    s = load_sample(name)
    (res,) = await _post(settings, s["raw"], s["headers"])
    assert res.status_code == 200

    rows = await conn.fetch("SELECT * FROM raw_alert")
    assert len(rows) == 1
    row = rows[0]
    body = json.loads(s["raw"])
    assert row["source"] == "sentry"
    assert row["source_project"] == ALLOWED_PROJECT
    assert row["event_id"] == body["data"]["event"]["event_id"]
    assert row["trigger_kind"] == ("new" if name == "new" else "regression")
    assert bytes(row["raw_body"]) == s["raw"]
    assert row["last_error_code"] is None


@pytest.mark.parametrize("name", SAMPLE_NAMES)
async def test_duplicate_keeps_one_row(conn, settings, name):
    s = load_sample(name)
    responses = await _post(settings, s["raw"], s["headers"], times=2)
    assert [r.status_code for r in responses] == [200, 200]
    assert await conn.fetchval("SELECT count(*) FROM raw_alert") == 1


async def test_bad_signature_401(conn, settings):
    s = load_sample("new")
    headers = {**s["headers"], SIGNATURE_HEADER: "0" * 64}
    (res,) = await _post(settings, s["raw"], headers)
    assert res.status_code == 401
    assert await conn.fetchval("SELECT count(*) FROM raw_alert") == 0


async def test_missing_signature_401(conn, settings):
    s = load_sample("new")
    headers = {k: v for k, v in s["headers"].items() if k != SIGNATURE_HEADER}
    (res,) = await _post(settings, s["raw"], headers)
    assert res.status_code == 401
    assert await conn.fetchval("SELECT count(*) FROM raw_alert") == 0


async def test_project_not_allowed_ignored(conn, settings):
    s = load_sample("new")
    other = replace(settings, sentry_allowed_projects=frozenset({"999"}))
    (res,) = await _post(other, s["raw"], s["headers"])
    assert res.status_code == 200
    assert await conn.fetchval("SELECT count(*) FROM raw_alert") == 0


def _closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def test_db_down_503_within_1s(settings):
    s = load_sample("new")
    down = replace(settings, database_url=f"postgresql://triage:triage@127.0.0.1:{_closed_port()}/triage")
    app = create_app(down)
    # DB가 죽어 있어도 앱은 뜬다
    async with app.router.lifespan_context(app):
        async with await _client(app) as client:
            started = time.monotonic()
            res = await client.post("/webhooks/sentry", content=s["raw"], headers=s["headers"])
            elapsed = time.monotonic() - started
    assert res.status_code == 503
    assert elapsed < 1.0


async def test_signature_checked_with_raw_body(conn, settings):
    """서명이 맞는 다른 바이트(재직렬화)는 그 바이트로 저장된다. 원시 본문을 그대로 쓰는지 확인."""
    s = load_sample("new")
    pretty = json.dumps(json.loads(s["raw"]), indent=2).encode()
    headers = {**s["headers"], SIGNATURE_HEADER: compute(settings.sentry_client_secret, pretty)}
    (res,) = await _post(settings, pretty, headers)
    assert res.status_code == 200
    assert bytes(await conn.fetchval("SELECT raw_body FROM raw_alert")) == pretty


SLACK_URL = "https://hooks.slack.test/services/T/B/X"


class SlackRecorder:
    """Slack 웹훅 대신 받는 MockTransport. 외부로 나가지 않는다."""

    def __init__(self) -> None:
        self.texts: list[str] = []
        self.status = 200
        self.release: asyncio.Event | None = None  # 설정하면 풀릴 때까지 응답을 미룬다

    async def handler(self, request: httpx.Request) -> httpx.Response:
        self.texts.append(json.loads(request.content)["text"])
        if self.release is not None:
            await self.release.wait()
        return httpx.Response(self.status)


@pytest.fixture
async def slack(monkeypatch):
    """엔드포인트의 Slack 전송이 실제 triage.slack 코드를 타되 MockTransport로 가게 한다."""
    recorder = SlackRecorder()
    async with httpx.AsyncClient(transport=httpx.MockTransport(recorder.handler)) as client:

        async def alert(summary, url):
            return await slack_module.send_alert(summary, url, client=client)

        async def store_failure(summary, url):
            return await slack_module.send_store_failure(summary, url, client=client)

        monkeypatch.setattr(webhook_module, "send_alert", alert)
        monkeypatch.setattr(webhook_module, "send_store_failure", store_failure)
        yield recorder


@pytest.fixture
def slack_settings(settings) -> Settings:
    return replace(settings, slack_webhook_url=SLACK_URL)


async def test_stored_sends_slack_alert(conn, slack_settings, slack):
    s = load_sample("new")
    (res,) = await _post(slack_settings, s["raw"], s["headers"])
    assert res.status_code == 200
    assert await conn.fetchval("SELECT count(*) FROM raw_alert") == 1
    assert len(slack.texts) == 1
    assert "장애 알림 (신규)" in slack.texts[0]


async def test_resent_alert_skips_slack(conn, slack_settings, slack):
    s = load_sample("new")
    responses = await _post(slack_settings, s["raw"], s["headers"], times=2)
    assert [r.status_code for r in responses] == [200, 200]
    assert await conn.fetchval("SELECT count(*) FROM raw_alert") == 1
    # 재전송은 이전에 받은 알림이라 Slack을 다시 보내지 않는다
    assert len(slack.texts) == 1


async def test_db_down_503_sends_store_failure(slack_settings, slack):
    s = load_sample("new")
    down = replace(slack_settings, database_url=f"postgresql://triage:triage@127.0.0.1:{_closed_port()}/triage")
    (res,) = await _post(down, s["raw"], s["headers"])
    assert res.status_code == 503
    # 장애 알림 뒤에 저장 실패 후속 메시지가 이어진다
    assert len(slack.texts) == 2
    assert "장애 알림" in slack.texts[0]
    assert "원본 저장에 실패" in slack.texts[1]


async def test_db_down_no_store_failure_when_alert_failed(slack_settings, slack):
    slack.status = 500
    s = load_sample("new")
    down = replace(slack_settings, database_url=f"postgresql://triage:triage@127.0.0.1:{_closed_port()}/triage")
    (res,) = await _post(down, s["raw"], s["headers"])
    assert res.status_code == 503
    # 장애 알림이 나가지 않았으면 후속 메시지도 보내지 않는다
    assert len(slack.texts) == 1


async def test_slack_failure_or_delay_does_not_block_200(conn, slack_settings, slack):
    slack.status = 500
    slack.release = asyncio.Event()
    s = load_sample("new")
    app = create_app(slack_settings)
    async with app.router.lifespan_context(app):
        async with await _client(app) as client:
            started = time.monotonic()
            res = await client.post("/webhooks/sentry", content=s["raw"], headers=s["headers"])
            elapsed = time.monotonic() - started
            # Slack이 아직 응답하지 않은 상태에서 이미 200을 받았다
            assert res.status_code == 200
            assert elapsed < 1.0
            assert not slack.release.is_set()
            assert len(app.state.slack_tasks) == 1
            slack.release.set()
    assert await conn.fetchval("SELECT count(*) FROM raw_alert") == 1
    assert len(slack.texts) == 1


async def test_no_slack_url_skips_slack(conn, settings, slack):
    s = load_sample("new")
    (res,) = await _post(settings, s["raw"], s["headers"])
    assert res.status_code == 200
    assert await conn.fetchval("SELECT count(*) FROM raw_alert") == 1
    assert slack.texts == []


async def test_bad_signature_401_skips_slack(conn, slack_settings, slack):
    s = load_sample("new")
    headers = {**s["headers"], SIGNATURE_HEADER: "0" * 64}
    (res,) = await _post(slack_settings, s["raw"], headers)
    assert res.status_code == 401
    assert slack.texts == []


def _log_lines(capsys) -> list[dict]:
    return [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]


async def test_endpoint_logs_events_without_secrets(conn, slack_settings, slack, capsys):
    slack.status = 500
    s = load_sample("new")
    bad = {**s["headers"], SIGNATURE_HEADER: "0" * 64}
    other = replace(slack_settings, sentry_allowed_projects=frozenset({"999"}))
    down = replace(slack_settings, database_url=f"postgresql://triage:triage@127.0.0.1:{_closed_port()}/triage")
    await _post(slack_settings, s["raw"], bad)
    await _post(other, s["raw"], s["headers"])
    await _post(slack_settings, s["raw"], s["headers"])
    await _post(down, s["raw"], s["headers"])

    lines = _log_lines(capsys)
    events = [line["event"] for line in lines]
    for name in (SIGNATURE_FAILED, WEBHOOK_IGNORED, WEBHOOK_RECEIVED, STORE_FAILED, SLACK_FAILED):
        assert name in events
    event_id = json.loads(s["raw"])["data"]["event"]["event_id"]
    received = next(line for line in lines if line["event"] == WEBHOOK_RECEIVED)
    assert received["event_id"] == event_id and received["duplicate"] is False
    # 백그라운드 Slack 태스크의 실패 로그에도 이벤트 식별자가 붙는다
    assert any(line["event"] == SLACK_FAILED and line.get("event_id") == event_id for line in lines)

    output = "\n".join(json.dumps(line, ensure_ascii=False) for line in lines)
    assert slack_settings.sentry_client_secret not in output
    assert s["headers"][SIGNATURE_HEADER] not in output
    assert SLACK_URL not in output
