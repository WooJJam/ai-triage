"""측정 대상 앱을 실제 uvicorn으로 띄운다. triage 코드는 바꾸지 않고 Slack 주소만 로컬 가짜 서버로 돌린다.

/__measure/*는 측정용 제어 경로다. 제품 코드의 비공개 필드(Database._pool)를 여기서만 쓴다.
"""

import asyncio
import json
import os
import time

import uvicorn

import triage.notify.slack.client as slack_client
from triage.core.config import Settings
from triage.main import create_app

SLACK_BASE = os.environ["MEASURE_SLACK_BASE"]
assert SLACK_BASE.startswith("http://127.0.0.1:"), "가짜 Slack은 로컬이어야 한다"
assert slack_client.API_BASE == "https://slack.com/api/", "Slack 주소 상수가 바뀌었다. 우회 방법을 다시 확인한다"
slack_client.API_BASE = SLACK_BASE

inner = create_app(
    Settings(
        sentry_client_secret=os.environ["MEASURE_SECRET"],
        sentry_allowed_projects=frozenset({os.environ["MEASURE_PROJECT"]}),
        sentry_rules={"ai-triage-new": "new", "ai-triage-regression": "regression"},
        database_url=os.environ["MEASURE_DATABASE_URL"],
        slack_bot_token=os.environ["MEASURE_SLACK_TOKEN"],
        slack_channel_id="CFAKE",
    )
)
arrivals: list[float] = []


async def reset_pool(warm: int) -> int:
    db = inner.state.db
    if db._pool is not None:
        db._pool.terminate()
        db._pool = None
    await db.open()
    conns = [await db._pool.acquire(timeout=5) for _ in range(warm)]
    for c in conns:
        await db._pool.release(c)
    arrivals.clear()
    return db._pool.get_size()


async def app(scope, receive, send):
    if scope["type"] == "http" and scope["path"].startswith("/__measure/"):
        action = scope["path"].rsplit("/", 1)[-1]
        out = {}
        if action.startswith("pool-"):
            out["size"] = await reset_pool(int(action.removeprefix("pool-")))
        elif action == "idle":
            while inner.state.slack_tasks:
                await asyncio.sleep(0.005)
            out["arrivals"] = list(arrivals)
        body = json.dumps(out).encode()
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
        await send({"type": "http.response.body", "body": body})
        return
    if scope["type"] == "http":
        arrivals.append(time.monotonic())
    await inner(scope, receive, send)


uvicorn.run(app, host="127.0.0.1", port=int(os.environ["MEASURE_APP_PORT"]), log_level="warning", access_log=False)
