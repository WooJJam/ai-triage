"""Sentry Issue Alert 웹훅 파싱과 선별.

서명 검증을 통과한 요청만 들어온다. 외부 API는 호출하지 않는다.

결과
- ignore: 처리 대상이 아님(다른 리소스, 허용하지 않은 프로젝트, 우리 규칙이 아님). 저장하지 않는다
- accept: 저장한다. 식별 정보가 빠졌으면 error_code를 달아 자동 실행 대상에서 뺀다
"""

import json
from dataclasses import dataclass
from typing import Any, Literal, Mapping

SOURCE = "sentry"
RESOURCE_HEADER = "sentry-hook-resource"
EVENT_ALERT = "event_alert"

ERR_INVALID_PAYLOAD = "invalid_payload"
ERR_MISSING_IDENTITY = "missing_identity"


@dataclass(frozen=True)
class Parsed:
    decision: Literal["accept", "ignore"]
    reason: str | None = None  # ignore 사유
    error_code: str | None = None  # accept지만 자동 실행에서 뺄 사유
    source_project: str | None = None
    event_id: str | None = None
    trigger_kind: str | None = None
    issue_id: str | None = None
    environment: str | None = None
    release: str | None = None


def _str(value: Any) -> str | None:
    if value is None or isinstance(value, (dict, list, bool)):
        return None
    s = str(value).strip()
    return s or None


def parse(
    raw: bytes,
    headers: Mapping[str, str],
    *,
    allowed_projects: frozenset[str],
    rules: Mapping[str, str],
) -> Parsed:
    resource = headers.get(RESOURCE_HEADER)
    if resource != EVENT_ALERT:
        return Parsed("ignore", reason=f"resource:{resource}")

    try:
        body = json.loads(raw)
        data = body["data"]
        event = data["event"]
        if not isinstance(event, dict):
            raise TypeError
    except (ValueError, KeyError, TypeError):
        return Parsed("accept", error_code=ERR_INVALID_PAYLOAD)

    if body.get("action") != "triggered":
        return Parsed("ignore", reason=f"action:{body.get('action')}")

    project = _str(event.get("project"))
    event_id = _str(event.get("event_id"))
    rule = _str(data.get("triggered_rule"))
    common = dict(
        source_project=project,
        event_id=event_id,
        issue_id=_str(event.get("issue_id")),
        environment=_str(event.get("environment")),
        release=_str(event.get("release")),
    )

    if project is not None and project not in allowed_projects:
        return Parsed("ignore", reason="project_not_allowed", **common)
    if rule is not None and rule not in rules:
        return Parsed("ignore", reason="unknown_rule", **common)

    trigger_kind = rules.get(rule) if rule else None
    if project is None or event_id is None or trigger_kind is None:
        return Parsed("accept", error_code=ERR_MISSING_IDENTITY, trigger_kind=trigger_kind, **common)

    return Parsed("accept", trigger_kind=trigger_kind, **common)
