"""PostgreSQL 접근(asyncpg).

DB가 죽어 있어도 앱은 떠야 하므로 시작 시 연결을 만들지 않는다(min_size=0).
연결과 쿼리에 짧은 제한 시간을 둬서 Sentry 응답 제한(1초) 안에 503을 돌려준다.
"""

import asyncio

import asyncpg

from triage.sentry.payload import SOURCE, Parsed

# 연결 수립, 쿼리 하나, 전체 작업 제한 시간(초). 합쳐서 1초를 넘지 않게 둔다
CONNECT_TIMEOUT = 0.3
QUERY_TIMEOUT = 0.3
TOTAL_TIMEOUT = 0.7

INSERT_RAW_ALERT = """
INSERT INTO raw_alert (source, source_project, event_id, trigger_kind, raw_body, last_error_code)
VALUES ($1, $2, $3, $4, $5, $6)
ON CONFLICT ON CONSTRAINT raw_alert_dedup DO NOTHING
RETURNING id
"""


class DatabaseUnavailable(Exception):
    """연결 실패, 제한 시간 초과, 쿼리 오류."""


class Database:
    def __init__(self, dsn: str) -> None:
        self._dsn = dsn
        self._pool: asyncpg.Pool | None = None

    async def open(self) -> None:
        if not self._dsn:
            return
        # min_size=0이면 풀 생성 시 연결하지 않는다. 실제 연결은 첫 요청에서
        self._pool = await asyncpg.create_pool(
            self._dsn,
            min_size=0,
            max_size=5,
            timeout=CONNECT_TIMEOUT,
            command_timeout=QUERY_TIMEOUT,
        )

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    async def insert_raw_alert(self, raw_body: bytes, parsed: Parsed) -> bool:
        """raw_alert에 저장한다. 새로 저장했으면 True, 중복이면 False."""
        if self._pool is None:
            raise DatabaseUnavailable("pool_not_open")
        try:
            row_id = await asyncio.wait_for(self._insert(raw_body, parsed), TOTAL_TIMEOUT)
        except (OSError, asyncio.TimeoutError, asyncpg.PostgresError, asyncpg.InterfaceError) as e:
            raise DatabaseUnavailable(type(e).__name__) from e
        return row_id is not None

    async def _insert(self, raw_body: bytes, parsed: Parsed):
        async with self._pool.acquire(timeout=CONNECT_TIMEOUT) as conn:
            return await conn.fetchval(
                INSERT_RAW_ALERT,
                SOURCE,
                parsed.source_project,
                parsed.event_id,
                parsed.trigger_kind,
                raw_body,
                parsed.error_code,
            )
