"""raw_alert 표 쿼리.

알림 출처의 파싱 결과를 모르게 단순 값만 받는다. 식별 정보는 (source, source_project, event_id, trigger_kind)다.
"""

from triage.storage.database import Database

INSERT_RAW_ALERT = """
INSERT INTO raw_alert (source, source_project, event_id, trigger_kind, raw_body, last_error_code)
VALUES ($1, $2, $3, $4, $5, $6)
ON CONFLICT ON CONSTRAINT raw_alert_dedup DO NOTHING
RETURNING id
"""

SET_SLACK_TS = "UPDATE raw_alert SET slack_ts = $2 WHERE id = $1"


# 이전에 받은 알림인지 확인한다. 식별 정보가 NULL이면 고유 제약처럼 중복으로 보지 않는다
RAW_ALERT_EXISTS = """
SELECT EXISTS (
    SELECT 1 FROM raw_alert
    WHERE source = $1 AND source_project = $2 AND event_id = $3 AND trigger_kind = $4
)
"""


async def alert_exists(
    db: Database,
    source: str,
    source_project: str | None,
    event_id: str | None,
    trigger_kind: str | None,
) -> bool:
    """같은 (source, source_project, event_id, trigger_kind)가 이미 저장돼 있으면 True."""
    return await db.run(
        lambda conn: conn.fetchval(RAW_ALERT_EXISTS, source, source_project, event_id, trigger_kind)
    )


async def insert_raw_alert(
    db: Database,
    source: str,
    source_project: str | None,
    event_id: str | None,
    trigger_kind: str | None,
    raw_body: bytes,
    error_code: str | None,
) -> int | None:
    """raw_alert에 저장한다. 새로 저장했으면 행 id, 중복이면 None."""
    return await db.run(
        lambda conn: conn.fetchval(
            INSERT_RAW_ALERT, source, source_project, event_id, trigger_kind, raw_body, error_code
        )
    )


async def set_slack_ts(db: Database, raw_alert_id: int, slack_ts: str) -> None:
    """Slack 부모 알림의 ts를 저장한다. 나중 단계가 같은 스레드에 답글을 단다."""
    await db.run(lambda conn: conn.execute(SET_SLACK_TS, raw_alert_id, slack_ts))
