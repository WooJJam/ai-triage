"""Slack 장애 알림과 진행 스레드의 메시지 모양.

장애 1건마다 부모 알림 메시지를 하나 보내고, 진행 상황은 그 메시지의 스레드 답글로 남긴다.
답글을 달 때마다 부모 메시지의 '처리 상태' 칸도 chat.update로 바꾼다.
메시지 모양은 build_* 순수 함수에만 있다. 전송은 client.py가 맡는다.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from triage.core.alert import AlertSummary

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


def store_failed_reply(error: str, *, outcome_unknown: bool = False) -> ProgressReply:
    """1단계에서 원본 저장에 실패했을 때의 답글.

    outcome_unknown이면 DB가 커밋했을 수 있는 오류(제한 시간 초과, 작업 중 연결 끊김)라 원본이 없다고 단정하지 않는다.
    """
    if outcome_unknown:
        summary = "알림 원본이 저장됐는지 확인하지 못했습니다."
        reason = "• DB 응답을 받지 못해 원본이 저장됐는지 확인하지 못했습니다. 저장되지 않았다면 자동 분석을 시작할 수 없습니다"
    else:
        summary = "알림 원본을 저장하지 못했습니다."
        reason = "• DB에 저장하지 못해 원본이 남지 않았습니다. 원본이 없으면 자동 분석을 시작할 수 없습니다"
    return ProgressReply(
        stage=Stage.RECEIVE,
        outcome=Outcome.FAILED,
        summary=summary,
        sections=(
            ReplySection("시도한 것", (f"1. 알림 원본을 DB에 저장 → 실패 ({code(error)})",)),
            ReplySection("실패 이유", (reason,)),
        ),
    )

