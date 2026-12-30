"""측정 도구: 가짜 Slack 서버, PostgreSQL 지연 프록시, 앱 프로세스, 웹훅 클라이언트.

실제 Slack으로 보내지 않는다. Slack 주소는 로컬 가짜 서버로 바꾸고, 외부 요청은 닫힌 로컬 프록시로 막는다.
결과(json, app.log)는 results/에 쌓이며 커밋하지 않는다.

실행(저장소 루트에서, Docker 필요):
    scripts/measure/pg.sh up
    .venv/bin/python scripts/measure/measure_a.py --out a.json
    .venv/bin/python scripts/measure/measure_b.py --out b.json   # 약 9분
    scripts/measure/pg.sh down
다른 위치의 코드를 재려면 REPO, DB 포트를 바꾸려면 PG_PORT 환경 변수를 준다.
"""

import asyncio
import json
import os
import secrets
import socket
import struct
import subprocess
import sys
import time
import uuid
from pathlib import Path

import asyncpg
import httpx

HERE = Path(__file__).resolve().parent
REPO = Path(os.environ.get("REPO", HERE.parents[1]))
RESULTS = HERE / "results"
RESULTS.mkdir(exist_ok=True)
PG_PORT = int(os.environ.get("PG_PORT", "25432"))
DSN = "postgresql://measure:measure@127.0.0.1:{}/measure"
sys.path.insert(0, str(REPO))
from triage.sentry.signature import SIGNATURE_HEADER, compute  # noqa: E402


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeSlack:
    """Slack Web API 대신 받는 로컬 HTTP 서버. 부모 알림, 답글, 상태 갱신을 나눠 센다."""

    def __init__(self, delay: float) -> None:
        self.delay = delay
        self.reset()
        self._seq = 0

    def reset(self) -> None:
        self.parents: list[str] = []
        self.replies: list[str] = []
        self.updates: list[str] = []

    async def start(self) -> str:
        server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.server = server
        return f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/api/"

    async def _handle(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        try:
            while True:
                head = (await r.readuntil(b"\r\n\r\n")).decode()
                path = head.split(" ", 2)[1]
                length = next(int(h.split(":")[1]) for h in head.split("\r\n") if h.lower().startswith("content-length:"))
                body = json.loads(await r.readexactly(length))
                method = path.rsplit("/", 1)[-1]
                self._seq += 1
                ts = f"1700000000.{self._seq:06d}"
                if method == "chat.postMessage" and "thread_ts" not in body:
                    self.parents.append(ts)
                elif method == "chat.postMessage":
                    self.replies.append(body["thread_ts"])
                else:
                    self.updates.append(body.get("ts", ""))
                await asyncio.sleep(self.delay)
                out = json.dumps({"ok": True, "ts": ts}).encode()
                w.write(b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\ncontent-length: %d\r\n\r\n" % len(out) + out)
                await w.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            w.close()


class DelayProxy:
    """앱과 PostgreSQL 사이의 TCP 프록시. 작업 종류별로 지연을 넣는다.

    connect는 시작 메시지를 늦게 넘긴다. 나머지는 쿼리를 바로 넘기고 응답을 늦게 돌려준다
    (DB는 실행했지만 응답이 늦은 상황). 취소 요청은 지연 없이 넘긴다.
    """

    def __init__(self) -> None:
        self.delays: dict[str, float] = {}
        self.seen: list[str] = []

    async def start(self) -> int:
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        return self.server.sockets[0].getsockname()[1]

    @staticmethod
    def kind(sql: str) -> str:
        s = sql.strip().upper()
        if s.startswith("INSERT INTO RAW_ALERT"):
            return "insert"
        if s.startswith("UPDATE RAW_ALERT"):
            return "update"
        if "PG_ADVISORY_UNLOCK_ALL" in s:
            return "reset"  # 연결을 풀에 돌려줄 때 asyncpg가 보내는 정리 쿼리
        return "select" if "RAW_ALERT" in s else "other"

    async def _handle(self, cr: asyncio.StreamReader, cw: asyncio.StreamWriter) -> None:
        uw = None
        back = None
        try:
            while True:
                n = struct.unpack("!I", await cr.readexactly(4))[0]
                packet = await cr.readexactly(n - 4)
                code = struct.unpack("!I", packet[:4])[0]
                if code == 80877103:  # SSLRequest
                    cw.write(b"N")
                    continue
                break
            if code != 80877102:  # CancelRequest가 아니면 새 연결
                self.seen.append("connect")
                await asyncio.sleep(self.delays.get("connect", 0))
            ur, uw = await asyncio.open_connection("127.0.0.1", PG_PORT)
            uw.write(struct.pack("!I", n) + packet)
            if code == 80877102:
                await ur.read()
                return
            hold = [0.0]
            loop = asyncio.get_running_loop()

            async def backward() -> None:
                while data := await ur.read(65536):
                    while (left := hold[0] - loop.time()) > 0:
                        await asyncio.sleep(left)
                    cw.write(data)
                    await cw.drain()

            back = asyncio.create_task(backward())
            statements: dict[bytes, str] = {}
            current = "other"
            while True:
                t = await cr.readexactly(1)
                n = struct.unpack("!I", await cr.readexactly(4))[0]
                body = await cr.readexactly(n - 4)
                run = None
                if t == b"P":
                    name, sql, _ = body.split(b"\0", 2)
                    statements[name] = self.kind(sql.decode())
                elif t == b"B":
                    current = statements.get(body.split(b"\0", 2)[1], "other")
                elif t == b"E":
                    run = current
                elif t == b"Q":
                    run = self.kind(body.decode(errors="replace"))
                if run:
                    self.seen.append(run)
                    hold[0] = loop.time() + self.delays.get(run, 0)
                uw.write(t + struct.pack("!I", n) + body)
                await uw.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            if back:
                back.cancel()
            if uw:
                uw.close()
            cw.close()


class Bench:
    def __init__(self, slack_delay: float) -> None:
        self.slack = FakeSlack(slack_delay)
        self.proxy = DelayProxy()
        self.secret = secrets.token_hex(32)  # 측정용 임의 값
        sample = json.loads((REPO / "samples/sentry-webhook/new.json").read_text())
        self.body = json.loads(sample["raw_body"]) if "raw_body" in sample else sample["body"]
        self.headers = {k: v for k, v in sample["headers"].items() if k.lower() not in ("host", "content-length", "transfer-encoding", "connection")}

    async def __aenter__(self) -> "Bench":
        self.slack_base = await self.slack.start()
        self.proxy_port = await self.proxy.start()
        self.pg = await asyncpg.connect(DSN.format(PG_PORT))
        self.procs: list[subprocess.Popen] = []
        return self

    async def __aexit__(self, *_: object) -> None:
        for p in self.procs:
            p.terminate()
            p.wait(10)
        await self.pg.close()

    async def start_app(self, db_port: int, slack: bool = True) -> httpx.AsyncClient:
        port = free_port()
        env = {
            "PATH": os.environ["PATH"],
            "PYTHONPATH": str(REPO),
            "MEASURE_SLACK_BASE": self.slack_base,
            "MEASURE_SECRET": self.secret,
            "MEASURE_PROJECT": str(self.body["data"]["event"]["project"]),
            "MEASURE_DATABASE_URL": DSN.format(db_port),
            "MEASURE_SLACK_TOKEN": "fake-token" if slack else "",
            "MEASURE_APP_PORT": str(port),
            # 주소 우회가 실패해도 밖으로 나가지 못하게 외부 요청은 닫힌 로컬 프록시로 보낸다
            "HTTPS_PROXY": "http://127.0.0.1:9",
            "HTTP_PROXY": "http://127.0.0.1:9",
            "NO_PROXY": "127.0.0.1",
        }
        log = open(RESULTS / "app.log", "ab")
        self.procs.append(subprocess.Popen([sys.executable, str(HERE / "app_server.py")], env=env, cwd=HERE, stdout=log, stderr=log))
        client = httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=15, trust_env=False)
        for _ in range(100):
            try:
                await client.get("/__measure/idle")
                return client
            except httpx.TransportError:
                await asyncio.sleep(0.1)
        raise RuntimeError("앱이 뜨지 않음. results/app.log 확인")

    def request(self, event_id: str | None = None) -> tuple[bytes, dict]:
        """event_id를 주면 그 값으로 바꾼 알림을 만든다."""
        body = json.loads(json.dumps(self.body))
        body["data"]["event"]["event_id"] = event_id or uuid.uuid4().hex
        raw = json.dumps(body, separators=(",", ":")).encode()
        return raw, {**self.headers, SIGNATURE_HEADER: compute(self.secret, raw)}

    async def post(self, client: httpx.AsyncClient, req: tuple[bytes, dict]) -> tuple[int, float]:
        t = time.perf_counter()
        res = await client.post("/webhooks/sentry", content=req[0], headers=req[1])
        return res.status_code, time.perf_counter() - t

    async def prepare(self, client: httpx.AsyncClient, warm: int) -> None:
        self.proxy.delays = {}
        await self.pg.execute("TRUNCATE raw_alert")
        size = (await client.get(f"/__measure/pool-{warm}")).json()["size"]
        assert size == warm, (size, warm)
        self.slack.reset()
        self.proxy.seen.clear()

    async def settle(self, client: httpx.AsyncClient) -> list[float]:
        """응답 뒤 백그라운드 작업과 DB에 남은 쿼리가 끝날 때까지 기다린다. 요청 도착 시각을 돌려준다."""
        arrivals = (await client.get("/__measure/idle")).json()["arrivals"]
        while await self.pg.fetchval("SELECT count(*) FROM pg_stat_activity WHERE state = 'active' AND pid <> pg_backend_pid() AND datname = 'measure'"):
            await asyncio.sleep(0.02)
        return arrivals

    async def rows(self) -> tuple[int, int]:
        r = await self.pg.fetchrow("SELECT count(*) AS n, count(slack_ts) AS ts FROM raw_alert")
        return r["n"], r["ts"]
