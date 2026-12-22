"""Slack 장애 알림과 진행 스레드.

장애 1건마다 부모 알림 메시지를 하나 보내고, 진행 상황은 그 메시지의 스레드 답글로 남긴다.
답글을 달 때마다 부모 메시지의 '처리 상태' 칸도 chat.update로 바꾼다.
Bot Token(chat.postMessage, chat.update)을 쓴다. Incoming Webhook은 ts를 돌려주지 않아 스레드와 수정이 안 된다.

원본 본문에서 요약만 뽑아 보낸다. 예외 메시지는 민감정보를 가리고 길이를 잘라 넣고, 제목, 브레드크럼, 요청 정보는 넣지 않는다.
메시지 모양은 build_* 순수 함수에만 있다. 전송은 실패해도 예외를 던지지 않는다.
"""

import json
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Mapping

import httpx
import structlog

from triage.log import SLACK_FAILED, SLACK_SKIPPED
from triage.mask import mask

log = structlog.get_logger(__name__)

API_BASE = "https://slack.com/api/"
TIMEOUT = httpx.Timeout(3.0)
EXCEPTION_VALUE_MAX = 300
_PROJECT_RE = re.compile(r"/projects/[^/]+/([^/]+)/")
_EVENT_PART_RE = re.compile(r"(/issues/[^/]+/)events/[^/]+/?$")
_KIND_LABEL = {"new": "신규", "regression": "재발"}
_KIND_COLOR = {"new": "#E01E5A", "regression": "#ECB22E"}
_UNKNOWN_COLOR = "#868686"


class Stage(StrEnum):
    """진행 답글을 다는 단계 묶음. 순서가 곧 진행 번호(n/4)다."""

    RECEIVE = "받기"
    ROOT_CAUSE = "원인 확정"
    FIX = "수정"
    DELIVER = "반영"

    @property
    def number(self) -> int:
        return list(Stage).index(self) + 1


STAGE_COUNT = len(Stage)


class Outcome(StrEnum):
    DONE = "완료"
    IN_PROGRESS = "진행 중"  # 묶음이 끝나지 않았지만 사람에게 알릴 지점(PR 올림, 병합 대기)
    FAILED = "실패"
    HANDED_OFF = "담당자 확인 필요"


_OUTCOME_EMOJI = {
    Outcome.DONE: ":white_check_mark:",
    Outcome.IN_PROGRESS: ":hourglass_flowing_sand:",
    Outcome.FAILED: ":x:",
    Outcome.HANDED_OFF: ":raising_hand:",
}
_OUTCOME_COLOR = {
    Outcome.DONE: "#2EB67D",
    Outcome.IN_PROGRESS: "#1D9BD1",
    Outcome.FAILED: "#E01E5A",
    Outcome.HANDED_OFF: "#ECB22E",
}

# 부모 알림을 처음 보낼 때의 처리 상태
INITIAL_STATUS = ":inbox_tray: 접수 중"

# 묶음이 끝났을 때 부모의 처리 상태. 다음에 무엇을 하는지만 쓴다
_NEXT_STATUS = {
    Stage.RECEIVE: "원인 찾는 중",
    Stage.ROOT_CAUSE: "코드 고치는 중",
    Stage.FIX: "PR 올리는 중",
}

@dataclass(frozen=True)
class AlertSummary:
    project: str | None = None
    environment: str | None = None
    trigger_kind: str | None = None  # new, regression
    exception_type: str | None = None
    exception_value: str | None = None  # 예외 메시지. EXCEPTION_VALUE_MAX자로 자른다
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


def esc(value: str | None) -> str:
    """Slack 제어 문자 이스케이프. 앱이 보낸 값에 <!channel> 같은 호출이 섞여도 글자로만 보이게 한다."""
    if not value:
        return "-"
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def code(value: str | None) -> str:
    """코드 이름, 파일:줄, 예외 이름을 `코드`로 감싼다. 값이 없으면 -."""
    if not value:
        return "-"
    safe = esc(value).replace("`", "'")
    return f"`{safe}`"


# 블록 조각. 메시지 모양은 아래 build_* 함수에만 있다


def _header(text: str) -> dict[str, Any]:
    # plain_text라 이스케이프하지 않는다
    return {"type": "header", "text": {"type": "plain_text", "text": text[:150], "emoji": True}}


def _section(mrkdwn: str) -> dict[str, Any]:
    return {"type": "section", "text": {"type": "mrkdwn", "text": mrkdwn[:3000]}}


def _context(mrkdwn: str) -> dict[str, Any]:
    return {"type": "context", "elements": [{"type": "mrkdwn", "text": mrkdwn[:3000]}]}


def _divider() -> dict[str, Any]:
    return {"type": "divider"}


def _button(label: str, url: str) -> dict[str, Any]:
    return {
        "type": "actions",
        "elements": [{"type": "button", "text": {"type": "plain_text", "text": label}, "url": url}],
    }


def build_status(stage: Stage, outcome: Outcome) -> str:
    """부모 메시지 '처리 상태' 칸의 글. 지금 무엇을 하는지와 진행 번호(n/4)."""
    n = f"({stage.number}/{STAGE_COUNT})"
    if outcome is Outcome.HANDED_OFF:
        return f"{_OUTCOME_EMOJI[outcome]} 담당자 확인 필요"
    if outcome is Outcome.FAILED:
        return f"{_OUTCOME_EMOJI[outcome]} {stage} 실패 {n}"
    if stage is Stage.DELIVER:
        if outcome is Outcome.IN_PROGRESS:
            return f":eyes: PR 검토 대기 {n}"
        return f"{_OUTCOME_EMOJI[outcome]} 반영 완료 {n}"
    if outcome is Outcome.DONE:
        return f":hourglass_flowing_sand: {_NEXT_STATUS[stage]} {n}"
    return f":hourglass_flowing_sand: {stage} 진행 중 {n}"


def build_alert_message(summary: AlertSummary, status: str) -> dict[str, Any]:
    """부모 알림 메시지(text, attachments). chat.postMessage와 chat.update에 같은 모양을 쓴다.

    status는 build_status나 INITIAL_STATUS가 만든 글이다(이 앱이 만든 값이라 이스케이프하지 않는다).
    """
    kind = _KIND_LABEL.get(summary.trigger_kind or "", "알 수 없음")
    color = _KIND_COLOR.get(summary.trigger_kind or "", _UNKNOWN_COLOR)
    project = summary.project or "-"
    exception = f"*{esc(summary.exception_type)}*"
    if summary.exception_value:
        exception += f"\n>{esc(summary.exception_value)}"
    blocks: list[dict[str, Any]] = [
        _header(f":rotating_light: {kind} 장애: {project}"),
        _section(exception),
        _divider(),
        {
            "type": "section",
            "fields": [
                {"type": "mrkdwn", "text": f"*환경*\n{esc(summary.environment)}"},
                {"type": "mrkdwn", "text": f"*오류 위치*\n{code(summary.error_location)}"},
                {"type": "mrkdwn", "text": f"*이벤트*\n{code(summary.event_id)}"},
                {"type": "mrkdwn", "text": f"*처리 상태*\n{status}"},
            ],
        },
    ]
    if summary.issue_url and summary.issue_url.startswith("https://"):
        blocks.append(_button("Sentry에서 보기", summary.issue_url))
    blocks.append(_context("ai-triage가 자동으로 처리합니다. 진행 상황은 스레드에서 볼 수 있어요"))
    text = f"{kind} 장애: {esc(project)} {esc(summary.exception_type)} ({status})"
    return {"text": text, "attachments": [{"color": color, "blocks": blocks}]}


@dataclass(frozen=True)
class ReplySection:
    """답글의 문단 하나. lines는 mrkdwn이다. 앱에서 온 값은 esc()나 code()로 감싸서 넣는다."""

    title: str
    lines: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProgressReply:
    """스레드 답글 하나. 단계마다 내용만 채우면 모양은 build_progress_reply가 맞춘다."""

    stage: Stage
    outcome: Outcome
    summary: str  # 요약 한 줄
    action_required: bool = False  # 사람이 할 일을 알리는 요약이면 굵게(section)
    sections: tuple[ReplySection, ...] = ()
    note: str | None = None  # 끝의 '참고:' 한 줄
    button: tuple[str, str] | None = None  # (글자, URL). PR 답글의 'PR 보기'


def build_progress_reply(reply: ProgressReply) -> dict[str, Any]:
    """스레드 답글 메시지(text, attachments)."""
    if reply.outcome is Outcome.HANDED_OFF:
        title = str(Outcome.HANDED_OFF)
    else:
        title = f"[{reply.stage.number}/{STAGE_COUNT}] {reply.stage} {reply.outcome}"
    blocks: list[dict[str, Any]] = [_header(f"{_OUTCOME_EMOJI[reply.outcome]} {title}"), _divider()]
    blocks.append(_section(f"*{reply.summary}*") if reply.action_required else _context(reply.summary))
    for sec in reply.sections:
        blocks.append(_section("\n".join([f"*{sec.title}*", *sec.lines])))
    if reply.note:
        blocks.append(_context(f"참고: {reply.note}"))
    if reply.button and reply.button[1].startswith("https://"):
        blocks.append(_button(*reply.button))
    return {"text": title, "attachments": [{"color": _OUTCOME_COLOR[reply.outcome], "blocks": blocks}]}


def store_failed_reply(error: str) -> ProgressReply:
    """1단계에서 원본 저장에 실패했을 때의 답글."""
    return ProgressReply(
        stage=Stage.RECEIVE,
        outcome=Outcome.FAILED,
        summary="알림 원본을 저장하지 못했습니다.",
        sections=(
            ReplySection("시도한 것", (f"1. 알림 원본을 DB에 저장 → 실패 ({code(error)})",)),
            ReplySection(
                "실패 이유",
                ("• DB에 저장하지 못해 원본이 남지 않았습니다. 원본이 없으면 자동 분석을 시작할 수 없습니다",),
            ),
        ),
    )


class SlackClient:
    """한 채널에 Bot Token으로 보낸다. 토큰이나 채널이 비어 있으면 아무것도 보내지 않는다."""

    def __init__(self, bot_token: str, channel_id: str, http: httpx.AsyncClient | None = None) -> None:
        self._token = bot_token
        self._channel = channel_id
        self._http = http

    @property
    def enabled(self) -> bool:
        return bool(self._token and self._channel)

    async def _call(self, method: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        """Slack Web API 호출. 성공하면 응답 본문, 실패하면 None. 토큰과 URL은 로그에 남기지 않는다."""
        if not self.enabled:
            log.info(SLACK_SKIPPED, reason="no_bot_token_or_channel", method=method)
            return None
        headers = {"Authorization": f"Bearer {self._token}"}
        body = {"channel": self._channel, **payload}
        url = API_BASE + method
        try:
            if self._http is None:
                async with httpx.AsyncClient(timeout=TIMEOUT) as c:
                    resp = await c.post(url, json=body, headers=headers)
            else:
                resp = await self._http.post(url, json=body, headers=headers, timeout=TIMEOUT)
        except Exception as e:  # 전송 실패는 밖으로 던지지 않는다
            log.warning(SLACK_FAILED, method=method, error=type(e).__name__)
            return None
        if not resp.is_success:
            log.warning(SLACK_FAILED, method=method, status=resp.status_code)
            return None
        try:
            data = resp.json()
        except ValueError:
            log.warning(SLACK_FAILED, method=method, error="invalid_json")
            return None
        if not isinstance(data, dict) or data.get("ok") is not True:
            # Slack 오류 코드(channel_not_found 등)는 비밀값이 아니다
            error = data.get("error") if isinstance(data, dict) else None
            log.warning(SLACK_FAILED, method=method, error=error or "not_ok")
            return None
        return data

    async def post_alert(self, summary: AlertSummary) -> str | None:
        """부모 알림을 보낸다. 성공하면 메시지 ts, 실패하면 None."""
        data = await self._call("chat.postMessage", build_alert_message(summary, INITIAL_STATUS))
        ts = data.get("ts") if data else None
        return ts if isinstance(ts, str) and ts else None

    async def post_progress(self, parent_ts: str, summary: AlertSummary, reply: ProgressReply) -> bool:
        """부모 스레드에 진행 답글을 달고 부모의 처리 상태를 바꾼다. 답글이 달렸으면 True.

        chat.update는 메시지 전체를 바꾸므로 부모를 다시 그릴 요약이 필요하다(raw_alert 원본으로 다시 만든다).
        """
        reply_message = build_progress_reply(reply)
        posted = await self._call("chat.postMessage", {"thread_ts": parent_ts, **reply_message})
        parent_message = build_alert_message(summary, build_status(reply.stage, reply.outcome))
        await self._call("chat.update", {"ts": parent_ts, **parent_message})
        return posted is not None
