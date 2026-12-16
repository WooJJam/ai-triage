"""Slack 장애 알림.

원본 본문에서 개인정보가 없는 요약만 뽑아 보낸다. 예외 메시지, 제목, 브레드크럼, 요청 정보는 넣지 않는다.
전송은 실패해도 예외를 던지지 않고 성공 여부만 돌려준다.
"""

import json
import re
from dataclasses import dataclass
from typing import Any, Mapping

import httpx
import structlog

log = structlog.get_logger(__name__)

TIMEOUT = httpx.Timeout(3.0)
_PROJECT_RE = re.compile(r"/projects/[^/]+/([^/]+)/")
_EVENT_PART_RE = re.compile(r"(/issues/[^/]+/)events/[^/]+/?$")
_KIND_LABEL = {"new": "신규", "regression": "재발"}


@dataclass(frozen=True)
class AlertSummary:
    project: str | None = None
    environment: str | None = None
    trigger_kind: str | None = None  # new, regression
    exception_type: str | None = None
    error_location: str | None = None  # 오류가 난 앱 코드 위치(in_app 프레임 중 마지막), 파일:줄
    issue_url: str | None = None
    event_id: str | None = None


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
        error_location=error_location,
        issue_url=issue_url,
        event_id=_str(event.get("event_id")),
    )


def _esc(value: str | None) -> str:
    """Slack mrkdwn 제어 문자 이스케이프. 앱이 보낸 값에 <!channel> 같은 호출이 섞여도 글자로만 보이게 한다."""
    if not value:
        return "-"
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def format_alert(summary: AlertSummary) -> str:
    kind = _KIND_LABEL.get(summary.trigger_kind or "", "알 수 없음")
    lines = [
        f":rotating_light: 장애 알림 ({kind})",
        f"프로젝트: {_esc(summary.project)}",
        f"환경: {_esc(summary.environment)}",
        f"예외: {_esc(summary.exception_type)}",
        f"오류 위치(앱 코드): {_esc(summary.error_location)}",
        f"Sentry: {_esc(summary.issue_url)}",
    ]
    return "\n".join(lines)


def format_store_failure(summary: AlertSummary) -> str:
    return "\n".join(
        [
            ":warning: 앞의 장애 알림은 원본 저장에 실패했습니다. 자동 분석이 시작되지 않습니다",
            f"이벤트: {_esc(summary.event_id)}",
            f"Sentry: {_esc(summary.issue_url)}",
        ]
    )


async def _post(webhook_url: str, text: str, client: httpx.AsyncClient | None) -> bool:
    if not webhook_url:
        log.info("slack_skipped", reason="no_webhook_url")
        return False
    try:
        if client is None:
            async with httpx.AsyncClient(timeout=TIMEOUT) as c:
                resp = await c.post(webhook_url, json={"text": text})
        else:
            resp = await client.post(webhook_url, json={"text": text}, timeout=TIMEOUT)
    except Exception as e:  # 전송 실패는 밖으로 던지지 않는다
        log.warning("slack_failed", error=type(e).__name__)
        return False
    if not resp.is_success:
        log.warning("slack_failed", status=resp.status_code)
        return False
    return True


async def send_alert(
    summary: AlertSummary, webhook_url: str, *, client: httpx.AsyncClient | None = None
) -> bool:
    return await _post(webhook_url, format_alert(summary), client)


async def send_store_failure(
    summary: AlertSummary, webhook_url: str, *, client: httpx.AsyncClient | None = None
) -> bool:
    return await _post(webhook_url, format_store_failure(summary), client)
