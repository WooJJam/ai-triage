"""Sentry 웹훅 본문에서 알림 요약(AlertSummary)을 뽑는다.

예외 메시지는 민감정보를 가리고 길이를 잘라 넣는다. 제목, 브레드크럼, 요청 정보는 넣지 않는다.
"""

import json
import re
from typing import Any, Mapping

from triage.core.alert import AlertSummary
from triage.core.mask import mask

EXCEPTION_VALUE_MAX = 300
_PROJECT_RE = re.compile(r"/projects/[^/]+/([^/]+)/")
_EVENT_PART_RE = re.compile(r"(/issues/[^/]+/)events/[^/]+/?$")


def _get(obj: Any, *keys: Any) -> Any:
    for key in keys:
        try:
            obj = obj[key]
        except (KeyError, IndexError, TypeError):
            return None
    return obj


def _str(value: Any) -> str | None:
    if value is None or isinstance(value, (dict, list, bool)):
        return None
    s = str(value).strip()
    return s or None


def _truncate(value: str | None, limit: int) -> str | None:
    if value is None or len(value) <= limit:
        return value
    return value[: limit - 1] + "…"


def build_summary(raw: bytes, rules: Mapping[str, str]) -> AlertSummary:
    """본문에서 알림 요약을 만든다. 읽을 수 없는 값은 None으로 둔다."""
    try:
        body = json.loads(raw)
    except (ValueError, TypeError):
        return AlertSummary()
    data = _get(body, "data")
    event = _get(data, "event")
    if not isinstance(event, dict):
        return AlertSummary()

    project = None
    url = _str(event.get("url"))
    if url and (m := _PROJECT_RE.search(url)):
        project = m.group(1)
    project = project or _str(event.get("project"))

    rule = _str(_get(data, "triggered_rule"))
    trigger_kind = rules.get(rule) if rule else None

    exception = _get(event, "exception", "values", -1)
    exception_type = _str(_get(exception, "type"))
    # 가린 뒤에 자른다. 먼저 자르면 잘린 민감정보가 규칙에 걸리지 않을 수 있다
    raw_value = _str(_get(exception, "value"))
    exception_value = _truncate(mask(raw_value).text, EXCEPTION_VALUE_MAX) if raw_value else None

    error_location = None
    frames = _get(exception, "stacktrace", "frames")
    if isinstance(frames, list):
        in_app = [f for f in frames if isinstance(f, dict) and f.get("in_app") is True]
        if in_app:
            last = in_app[-1]
            name = _str(last.get("filename")) or _str(last.get("module"))
            line = _str(last.get("lineno"))
            if name:
                error_location = f"{name}:{line}" if line else name

    issue_url = _str(event.get("web_url"))
    if issue_url:
        issue_url = _EVENT_PART_RE.sub(r"\1", issue_url)

    return AlertSummary(
        project=project,
        environment=_str(event.get("environment")),
        trigger_kind=trigger_kind,
        exception_type=exception_type,
        exception_value=exception_value,
        error_location=error_location,
        issue_url=issue_url,
        event_id=_str(event.get("event_id")),
    )
