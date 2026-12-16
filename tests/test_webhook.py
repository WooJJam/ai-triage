import json
import os
import socket
import time
from dataclasses import replace

import asyncpg
import httpx
import pytest

from tests.conftest import ROOT, SAMPLE_NAMES, load_sample
from triage.config import Settings
from triage.main import create_app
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
