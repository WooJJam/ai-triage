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
from triage.core.config import Settings
from triage.core.log import (
    SIGNATURE_FAILED,
    SLACK_FAILED,
    SLACK_SKIPPED,
    SLACK_TS_SAVE_FAILED,
    STORE_FAILED,
    WEBHOOK_IGNORED,
    WEBHOOK_RECEIVED,
)
from triage.main import create_app
from triage.notify.slack.client import SlackClient
from triage.receive import service as service_module
from triage.sentry.signature import SIGNATURE_HEADER, compute
from triage.storage.database import Database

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
    for sql in sorted((ROOT / "db" / "init").glob("*.sql")):
        await c.execute(sql.read_text())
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


SLACK_TOKEN = "xoxb-test-token-should-not-be-logged"
SLACK_CHANNEL = "C0TEST"
PARENT_TS = "1700000000.000100"


class SlackRecorder:
    """Slack Web API 대신 받는 MockTransport. 외부로 나가지 않는다."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.parent_ok = True  # False면 부모 알림(chat.postMessage, thread_ts 없음)이 실패한다
        self.release: asyncio.Event | None = None  # 설정하면 풀릴 때까지 응답을 미룬다

    async def handler(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content)
        self.calls.append((method, body))
        if self.release is not None:
            await self.release.wait()
        is_parent = method == "chat.postMessage" and "thread_ts" not in body
        if is_parent and not self.parent_ok:
            return httpx.Response(200, json={"ok": False, "error": "channel_not_found"})
        return httpx.Response(200, json={"ok": True, "ts": PARENT_TS if is_parent else "1700000000.000200"})

    def methods(self) -> list[str]:
        return [m if "thread_ts" not in b else "reply" for m, b in self.calls]


@pytest.fixture
async def slack(monkeypatch):
    """엔드포인트의 Slack 전송이 실제 SlackClient 코드를 타되 MockTransport로 가게 한다."""
    recorder = SlackRecorder()
    async with httpx.AsyncClient(transport=httpx.MockTransport(recorder.handler)) as http:

        def client(token, channel):
            return SlackClient(token, channel, http)

        monkeypatch.setattr(service_module, "SlackClient", client)
        yield recorder


@pytest.fixture
def slack_settings(settings) -> Settings:
    return replace(settings, slack_bot_token=SLACK_TOKEN, slack_channel_id=SLACK_CHANNEL)


def _down(s: Settings) -> Settings:
    return replace(s, database_url=f"postgresql://triage:triage@127.0.0.1:{_closed_port()}/triage")


async def test_stored_posts_alert_and_saves_ts(conn, slack_settings, slack):
    s = load_sample("new")
    (res,) = await _post(slack_settings, s["raw"], s["headers"])
    assert res.status_code == 200
    assert await conn.fetchval("SELECT slack_ts FROM raw_alert") == PARENT_TS
    # 저장 성공은 답글을 달지 않는다. [1/4] 받기 완료는 받기 묶음이 끝날 때 단다
    assert slack.methods() == ["chat.postMessage"]
    ((_, parent),) = slack.calls
    assert parent["channel"] == SLACK_CHANNEL
    assert "신규" in parent["text"] and "접수 중" in parent["text"]


async def test_resent_alert_skips_slack(conn, slack_settings, slack):
    s = load_sample("new")
    responses = await _post(slack_settings, s["raw"], s["headers"], times=2)
    assert [r.status_code for r in responses] == [200, 200]
    assert await conn.fetchval("SELECT count(*) FROM raw_alert") == 1
    # 재전송은 고유 제약에 걸려 새 행 id가 없으므로 Slack을 다시 보내지 않는다
    assert slack.methods() == ["chat.postMessage"]


async def test_concurrent_duplicates_post_one_alert(conn, slack_settings, slack):
    """같은 알림 10건이 동시에 와도 저장한 요청만 부모 알림을 보낸다."""
    s = load_sample("new")
    app = create_app(slack_settings)
    async with app.router.lifespan_context(app):
        async with await _client(app) as client:
            # 연결을 미리 만들어 10건이 저장 단계에서 겹치게 한다
            await asyncio.gather(*(app.state.db.run(lambda c: c.fetchval("SELECT 1")) for _ in range(5)))
            responses = await asyncio.gather(
                *(client.post("/webhooks/sentry", content=s["raw"], headers=s["headers"]) for _ in range(10))
            )
    assert [r.status_code for r in responses] == [200] * 10
    assert await conn.fetchval("SELECT count(*) FROM raw_alert") == 1
    assert await conn.fetchval("SELECT slack_ts FROM raw_alert") == PARENT_TS
    assert slack.methods() == ["chat.postMessage"]


async def test_missing_identity_saved_and_alerted_each_time(conn, slack_settings, slack):
    """식별 정보가 NULL이면 고유 제약이 중복으로 보지 않아 올 때마다 저장하고 알린다."""
    s = load_sample("new")
    body = json.loads(s["raw"])
    del body["data"]["event"]["event_id"]
    raw = json.dumps(body, separators=(",", ":")).encode()
    headers = {**s["headers"], SIGNATURE_HEADER: compute(slack_settings.sentry_client_secret, raw)}
    responses = await _post(slack_settings, raw, headers, times=2)
    assert [r.status_code for r in responses] == [200, 200]
    assert await conn.fetchval("SELECT count(*) FROM raw_alert WHERE event_id IS NULL") == 2
    assert await conn.fetchval("SELECT count(slack_ts) FROM raw_alert") == 2
    assert slack.methods() == ["chat.postMessage", "chat.postMessage"]


async def test_slow_db_one_query_before_response(conn, slack_settings, slack, monkeypatch):
    """응답 전 DB 작업은 저장 하나다. 작업마다 0.6초가 걸려도 1초 안에 200을 돌려준다."""
    original = Database.run
    calls: list[float] = []

    async def slow_run(self, work):
        calls.append(time.monotonic())
        await asyncio.sleep(0.6)
        return await original(self, work)

    monkeypatch.setattr(Database, "run", slow_run)
    s = load_sample("new")
    app = create_app(slack_settings)
    async with app.router.lifespan_context(app):
        async with await _client(app) as client:
            started = time.monotonic()
            res = await client.post("/webhooks/sentry", content=s["raw"], headers=s["headers"])
            elapsed = time.monotonic() - started
            responded_calls = len(calls)
    assert res.status_code == 200
    assert elapsed < 1.0
    assert responded_calls == 1
    # slack_ts 저장은 응답 뒤 백그라운드에서 한다
    assert len(calls) == 2
    assert await conn.fetchval("SELECT slack_ts FROM raw_alert") == PARENT_TS


async def test_db_down_503_replies_store_failure(slack_settings, slack):
    s = load_sample("new")
    (res,) = await _post(_down(slack_settings), s["raw"], s["headers"])
    assert res.status_code == 503
    assert slack.methods() == ["chat.postMessage", "reply", "chat.update"]
    (_, _), (_, reply), (_, update) = slack.calls
    assert reply["thread_ts"] == PARENT_TS
    assert reply["text"] == "[1/4] 받기 실패"
    reply_text = json.dumps(reply, ensure_ascii=False)
    assert "자동 분석을 시작할 수 없습니다" in reply_text
    # 연결 거부는 쿼리를 보내기 전이라 원본이 없다고 단정한다
    assert "`ConnectionRefusedError`" in reply_text
    assert "원본이 남지 않았습니다" in reply_text
    assert ":x: 받기 실패 (1/4)" in json.dumps(update, ensure_ascii=False)


@pytest.mark.parametrize(
    ("error", "unknown"),
    [
        ("TimeoutError", True),
        ("ConnectionDoesNotExistError", True),
        ("ConnectionRefusedError", False),
        ("pool_not_open", False),
        ("UndefinedTableError", False),
    ],
)
def test_outcome_unknown_only_when_commit_possible(error, unknown):
    assert service_module.DatabaseUnavailable(error).outcome_unknown is unknown


@pytest.mark.parametrize("error", ["TimeoutError", "ConnectionDoesNotExistError"])
async def test_store_outcome_unknown_reply_does_not_claim_missing(conn, slack_settings, slack, monkeypatch, error):
    """제한 시간 초과나 작업 중 연결 끊김은 커밋했을 수 있어 저장 여부를 확인하지 못했다고 알린다."""

    async def fail(*args, **kwargs):
        raise service_module.DatabaseUnavailable(error)

    monkeypatch.setattr(service_module, "insert_raw_alert", fail)
    s = load_sample("new")
    (res,) = await _post(slack_settings, s["raw"], s["headers"])
    assert res.status_code == 503
    assert slack.methods() == ["chat.postMessage", "reply", "chat.update"]
    reply_text = json.dumps(slack.calls[1][1], ensure_ascii=False)
    assert f"`{error}`" in reply_text
    assert "저장됐는지 확인하지 못했습니다" in reply_text
    assert "원본이 남지 않았습니다" not in reply_text


async def test_parent_alert_failed_no_reply(conn, slack_settings, slack):
    slack.parent_ok = False
    s = load_sample("new")
    (res,) = await _post(slack_settings, s["raw"], s["headers"])
    assert res.status_code == 200
    assert await conn.fetchval("SELECT count(*) FROM raw_alert") == 1
    assert await conn.fetchval("SELECT slack_ts FROM raw_alert") is None
    # 부모 ts가 없으니 답글과 상태 갱신을 하지 않는다
    assert slack.methods() == ["chat.postMessage"]


async def test_db_down_parent_alert_failed_no_reply(slack_settings, slack):
    slack.parent_ok = False
    s = load_sample("new")
    (res,) = await _post(_down(slack_settings), s["raw"], s["headers"])
    assert res.status_code == 503
    assert slack.methods() == ["chat.postMessage"]


async def test_slack_ts_save_failure_keeps_200(conn, slack_settings, slack, monkeypatch, capsys):
    async def fail(db, raw_alert_id, slack_ts):
        raise service_module.DatabaseUnavailable("TimeoutError")

    monkeypatch.setattr(service_module, "set_slack_ts", fail)
    s = load_sample("new")
    (res,) = await _post(slack_settings, s["raw"], s["headers"])
    assert res.status_code == 200
    assert await conn.fetchval("SELECT slack_ts FROM raw_alert") is None
    assert slack.methods() == ["chat.postMessage"]
    assert any(line["event"] == SLACK_TS_SAVE_FAILED for line in _log_lines(capsys))


async def test_slack_failure_or_delay_does_not_block_200(conn, slack_settings, slack):
    slack.parent_ok = False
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
            # 부모 알림과 그 뒤 처리를 하는 태스크 하나가 아직 도는 중이다
            pending = len(app.state.slack_tasks)
            slack.release.set()
            assert pending == 1
    assert await conn.fetchval("SELECT count(*) FROM raw_alert") == 1
    assert slack.methods() == ["chat.postMessage"]


@pytest.mark.parametrize(
    ("token", "channel"), [("", ""), (SLACK_TOKEN, ""), ("", SLACK_CHANNEL)], ids=["both", "channel", "token"]
)
async def test_missing_slack_settings_skips_slack(conn, settings, slack, token, channel):
    s = load_sample("new")
    partial = replace(settings, slack_bot_token=token, slack_channel_id=channel)
    (res,) = await _post(partial, s["raw"], s["headers"])
    assert res.status_code == 200
    assert await conn.fetchval("SELECT count(*) FROM raw_alert") == 1
    assert await conn.fetchval("SELECT slack_ts FROM raw_alert") is None
    assert slack.calls == []


async def test_bad_signature_401_skips_slack(conn, slack_settings, slack):
    s = load_sample("new")
    headers = {**s["headers"], SIGNATURE_HEADER: "0" * 64}
    (res,) = await _post(slack_settings, s["raw"], headers)
    assert res.status_code == 401
    assert slack.calls == []


def _log_lines(capsys) -> list[dict]:
    return [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]


async def test_endpoint_logs_events_without_secrets(conn, slack_settings, slack, capsys):
    slack.parent_ok = False
    s = load_sample("new")
    bad = {**s["headers"], SIGNATURE_HEADER: "0" * 64}
    other = replace(slack_settings, sentry_allowed_projects=frozenset({"999"}))
    await _post(slack_settings, s["raw"], bad)
    await _post(other, s["raw"], s["headers"])
    await _post(slack_settings, s["raw"], s["headers"])
    await _post(_down(slack_settings), s["raw"], s["headers"])

    lines = _log_lines(capsys)
    events = [line["event"] for line in lines]
    for name in (SIGNATURE_FAILED, WEBHOOK_IGNORED, WEBHOOK_RECEIVED, STORE_FAILED, SLACK_FAILED, SLACK_SKIPPED):
        assert name in events
    event_id = json.loads(s["raw"])["data"]["event"]["event_id"]
    received = next(line for line in lines if line["event"] == WEBHOOK_RECEIVED)
    assert received["event_id"] == event_id and received["duplicate"] is False
    # 백그라운드 Slack 태스크의 실패 로그에도 이벤트 식별자가 붙는다
    assert any(line["event"] == SLACK_FAILED and line.get("event_id") == event_id for line in lines)

    output = "\n".join(json.dumps(line, ensure_ascii=False) for line in lines)
    assert slack_settings.sentry_client_secret not in output
    assert s["headers"][SIGNATURE_HEADER] not in output
    assert SLACK_TOKEN not in output
    assert "slack.com" not in output
