"""PostgreSQL 연결 풀(asyncpg).

DB가 죽어 있어도 앱은 떠야 하므로 시작 시 연결을 만들지 않는다(min_size=0).
연결과 쿼리에 짧은 제한 시간을 둬서 Sentry 응답 제한(1초) 안에 503을 돌려준다.
표마다의 쿼리는 같은 패키지의 표 이름 모듈(raw_alert.py 등)에 둔다.
"""

import asyncio
from collections.abc import Awaitable, Callable
from typing import TypeVar

import asyncpg

# 연결 수립, 쿼리 하나, 전체 작업 제한 시간(초). 합쳐서 1초를 넘지 않게 둔다
CONNECT_TIMEOUT = 0.3
QUERY_TIMEOUT = 0.3
TOTAL_TIMEOUT = 0.7

T = TypeVar("T")

# 쿼리를 보낸 뒤에도 날 수 있어 DB가 커밋했는지 알 수 없는 오류.
# 제한 시간 초과와 작업 중 연결 끊김이다. 둘 다 행이 저장된 채로 나는 것을 확인했다
OUTCOME_UNKNOWN_ERRORS = frozenset({"TimeoutError", "ConnectionDoesNotExistError"})


class DatabaseUnavailable(Exception):
    """연결 실패, 제한 시간 초과, 쿼리 오류. 메시지는 원래 예외의 이름이다."""

    @property
    def outcome_unknown(self) -> bool:
        """작업이 DB에 반영됐는지 알 수 없으면 True. 그 밖의 오류는 반영되지 않았다."""
        return str(self) in OUTCOME_UNKNOWN_ERRORS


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

    async def run(self, work: Callable[[asyncpg.Connection], Awaitable[T]]) -> T:
        """연결 하나를 빌려 work를 실행한다. 실패는 모두 DatabaseUnavailable로 바꾼다."""
        if self._pool is None:
            raise DatabaseUnavailable("pool_not_open")
        pool = self._pool

        async def acquire_and_run() -> T:
            async with pool.acquire(timeout=CONNECT_TIMEOUT) as conn:
                return await work(conn)

        try:
            return await asyncio.wait_for(acquire_and_run(), TOTAL_TIMEOUT)
        except (OSError, asyncio.TimeoutError, asyncpg.PostgresError, asyncpg.InterfaceError) as e:
            raise DatabaseUnavailable(type(e).__name__) from e
