-- 1단계 알림 수신: 웹훅 원본 저장
-- 식별 정보가 없으면 해당 칼럼은 NULL, last_error_code='missing_identity'로 남긴다
CREATE TABLE raw_alert (
    id              BIGSERIAL   PRIMARY KEY,
    source          TEXT        NOT NULL,            -- 'sentry'
    source_project  TEXT,                            -- data.event.project
    event_id        TEXT,                            -- data.event.event_id
    trigger_kind    TEXT,                            -- 'new' | 'regression'
    raw_body        BYTEA       NOT NULL,            -- 받은 바이트 그대로
    received_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    handed_off_at   TIMESTAMPTZ,                     -- 2단계에서 사용
    next_attempt_at TIMESTAMPTZ,                     -- 2단계에서 사용
    last_error_code TEXT,
    CONSTRAINT raw_alert_dedup UNIQUE (source, source_project, event_id, trigger_kind)
);
