"""알림 요약 데이터 타입.

알림 출처(sentry/)가 만들고 알림 채널(notify/)이 쓴다. 둘이 서로를 모르게 core에 둔다.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class AlertSummary:
    project: str | None = None
    environment: str | None = None
    trigger_kind: str | None = None  # new, regression
    exception_type: str | None = None
    exception_value: str | None = None  # 예외 메시지. 출처 쪽에서 민감정보를 가리고 길이를 자른다
    error_location: str | None = None  # 오류가 난 앱 코드 위치(in_app 프레임 중 마지막), 파일:줄
    issue_url: str | None = None
    event_id: str | None = None
