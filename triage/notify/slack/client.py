"""Slack Web API 클라이언트.

Bot Token(chat.postMessage, chat.update)을 쓴다. Incoming Webhook은 ts를 돌려주지 않아 스레드와 수정이 안 된다.
전송은 실패해도 예외를 던지지 않는다.
"""

from typing import Any

import httpx
import structlog

from triage.core.alert import AlertSummary
from triage.core.log import SLACK_FAILED, SLACK_SKIPPED
from triage.notify.slack.message import (
    INITIAL_STATUS,
    ProgressReply,
    build_alert_message,
    build_progress_reply,
    build_status,
)

log = structlog.get_logger(__name__)

API_BASE = "https://slack.com/api/"
TIMEOUT = httpx.Timeout(3.0)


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
