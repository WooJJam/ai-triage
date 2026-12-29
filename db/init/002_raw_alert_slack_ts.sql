-- 1단계 알림 수신: Slack 부모 알림 메시지의 ts
-- 장애 1건의 진행 상황을 이 메시지의 스레드 답글로 남긴다. 나중 단계(워커, LangGraph)도 이 값으로 같은 스레드에 단다
-- Slack을 보내지 않았거나 부모 알림이 실패하면 NULL
ALTER TABLE raw_alert ADD COLUMN slack_ts TEXT;
