import json

import httpx
import pytest

from tests.conftest import SAMPLE_NAMES, load_sample
from triage.config import load_settings
from triage.slack import (
    EXCEPTION_VALUE_MAX,
    INITIAL_STATUS,
    Outcome,
    SlackClient,
    Stage,
    build_alert_message,
    build_progress_reply,
    build_status,
    build_summary,
)

RULES = load_settings().sentry_rules
TOKEN = "xoxb-test-token"
CHANNEL = "C0TEST"
ISSUE_URL = "https://sentry.io/organizations/woojjam-o7/issues/7879549138/"
EXCEPTION_VALUE = "Sentry webhook verification NDGL-local-verify-03"


def _summary(name: str):
    return build_summary(load_sample(name)["raw"], RULES)


def _blocks(message: dict) -> list[dict]:
    return message["attachments"][0]["blocks"]


def _field(message: dict, title: str) -> str:
    fields = next(b for b in _blocks(message) if b.get("fields"))["fields"]
    prefix = f"*{title}*\n"
    return next(f["text"][len(prefix):] for f in fields if f["text"].startswith(prefix))


@pytest.mark.parametrize(
    ("name", "kind"),
    [("new", "new"), ("regression-1", "regression"), ("regression-2", "regression")],
)
def test_summary(name, kind):
    s = _summary(name)
    assert s.project == "ndgl"
    assert s.environment == "local-verification"
    assert s.trigger_kind == kind
    assert s.exception_type == "UnsupportedOperationException"
    assert s.exception_value == EXCEPTION_VALUE
    assert s.error_location == "SentryWebhookVerificationController.java:17"
    assert s.issue_url == ISSUE_URL


def test_project_falls_back_to_id():
    body = json.loads(load_sample("new")["raw"])
    del body["data"]["event"]["url"]
    s = build_summary(json.dumps(body).encode(), RULES)
    assert s.project == str(body["data"]["event"]["project"])


def test_exception_value_truncated():
    body = json.loads(load_sample("new")["raw"])
    body["data"]["event"]["exception"]["values"][-1]["value"] = "x" * 1000
    s = build_summary(json.dumps(body).encode(), RULES)
    assert len(s.exception_value) == EXCEPTION_VALUE_MAX
    assert s.exception_value.endswith("…")


def test_invalid_body():
    s = build_summary(b"not json", RULES)
    assert s.project is None and s.exception_type is None
    assert "알 수 없음" in build_alert_message(s, INITIAL_STATUS)["text"]


def test_alert_message_shape():
    message = build_alert_message(_summary("new"), INITIAL_STATUS)
    blocks = _blocks(message)
    assert message["attachments"][0]["color"]
    assert "신규" in message["text"]
    assert blocks[0]["type"] == "header" and "신규" in blocks[0]["text"]["text"]
    assert "ndgl" in blocks[0]["text"]["text"]
    assert blocks[1]["text"]["text"] == f"*UnsupportedOperationException*\n{EXCEPTION_VALUE}"
    assert _field(message, "환경") == "local-verification"
    assert _field(message, "오류 위치") == "SentryWebhookVerificationController.java:17"
    assert _field(message, "이벤트") == _summary("new").event_id
    assert _field(message, "처리 상태") == INITIAL_STATUS
    button = next(b for b in blocks if b["type"] == "actions")["elements"][0]
    assert button["text"]["text"] == "Sentry에서 보기" and button["url"] == ISSUE_URL
    assert blocks[-1]["type"] == "context"


def test_alert_message_status_replaced():
    status = build_status(Stage.RECEIVE, Outcome.FAILED, "원본 저장 실패")
    message = build_alert_message(_summary("regression-1"), status)
    assert _field(message, "처리 상태") == "받기 실패: 원본 저장 실패"
    assert "재발" in message["text"]


@pytest.mark.parametrize("name", SAMPLE_NAMES)
def test_message_has_no_original_content(name):
    """예외 메시지 외의 원본(제목, 브레드크럼, 요청, 릴리스)은 넣지 않는다."""
    event = json.loads(load_sample(name)["raw"])["data"]["event"]
    s = _summary(name)
    text = json.dumps(
        [build_alert_message(s, INITIAL_STATUS), build_progress_reply(Stage.RECEIVE, Outcome.DONE, "x")],
        ensure_ascii=False,
    )
    assert event["title"] not in text
    assert event["release"] not in text
    assert event["request"]["url"] not in text
    for crumb in event["breadcrumbs"]["values"]:
        if crumb.get("message"):
            assert crumb["message"] not in text


def test_mrkdwn_escaped():
    body = json.loads(load_sample("new")["raw"])
    body["data"]["event"]["exception"]["values"][-1]["type"] = "<!channel> A&B"
    body["data"]["event"]["exception"]["values"][-1]["value"] = "<@U123> hi"
    message = build_alert_message(build_summary(json.dumps(body).encode(), RULES), INITIAL_STATUS)
    text = json.dumps(message, ensure_ascii=False)
    assert "<!channel>" not in text and "<@U123>" not in text
    assert "&lt;!channel&gt; A&amp;B" in _blocks(message)[1]["text"]["text"]
    assert "&lt;@U123&gt; hi" in _blocks(message)[1]["text"]["text"]


def test_progress_reply_shape():
    reply = build_progress_reply(Stage.RECEIVE, Outcome.FAILED, "원본 저장 실패(TimeoutError), 자동 분석 시작 안 함")
    line = _blocks(reply)[0]["text"]["text"]
    assert "*받기 실패*" in line and "원본 저장 실패(TimeoutError)" in line
    assert reply["text"].startswith("받기 실패")
    assert reply["attachments"][0]["color"]


class SlackApi:
    """Slack Web API 대신 받는 MockTransport 핸들러."""

    def __init__(self, response=None) -> None:
        self.calls: list[tuple[str, dict, httpx.Headers]] = []
        self.response = response or (lambda method, body: httpx.Response(200, json={"ok": True, "ts": "111.222"}))

    def __call__(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content)
        self.calls.append((method, body, request.headers))
        return self.response(method, body)


def _client(api: SlackApi, token: str = TOKEN, channel: str = CHANNEL) -> tuple[SlackClient, httpx.AsyncClient]:
    http = httpx.AsyncClient(transport=httpx.MockTransport(api))
    return SlackClient(token, channel, http), http


async def test_post_alert_returns_ts():
    api = SlackApi()
    slack, http = _client(api)
    async with http:
        assert await slack.post_alert(_summary("new")) == "111.222"
    ((method, body, headers),) = api.calls
    assert method == "chat.postMessage"
    assert headers["authorization"] == f"Bearer {TOKEN}"
    assert body["channel"] == CHANNEL
    assert "thread_ts" not in body
    assert body["attachments"][0]["blocks"][0]["type"] == "header"


async def test_post_progress_replies_and_updates_parent():
    api = SlackApi()
    slack, http = _client(api)
    async with http:
        ok = await slack.post_progress("111.222", _summary("new"), Stage.RECEIVE, Outcome.IN_PROGRESS, "원본 저장 완료")
    assert ok is True
    (reply_method, reply, _), (update_method, update, _) = api.calls
    assert reply_method == "chat.postMessage" and reply["thread_ts"] == "111.222"
    assert "원본 저장 완료" in reply["attachments"][0]["blocks"][0]["text"]["text"]
    assert update_method == "chat.update" and update["ts"] == "111.222" and update["channel"] == CHANNEL
    assert _field(update, "처리 상태") == "받기 진행 중: 원본 저장 완료"


def _raise(exc):
    def response(method, body):
        raise exc("boom")

    return response


@pytest.mark.parametrize(
    "response",
    [
        lambda m, b: httpx.Response(500),
        lambda m, b: httpx.Response(429),
        lambda m, b: httpx.Response(200, json={"ok": False, "error": "channel_not_found"}),
        lambda m, b: httpx.Response(200, text="not json"),
        _raise(httpx.ConnectError),
        _raise(httpx.ReadTimeout),
        _raise(httpx.ConnectTimeout),
    ],
    ids=["5xx", "429", "not_ok", "invalid_json", "connect", "read_timeout", "connect_timeout"],
)
async def test_send_failure_returns_none(response):
    api = SlackApi(response)
    slack, http = _client(api)
    async with http:
        s = _summary("regression-1")
        assert await slack.post_alert(s) is None
        assert await slack.post_progress("111.222", s, Stage.RECEIVE, Outcome.FAILED, "x") is False


@pytest.mark.parametrize(("token", "channel"), [("", CHANNEL), (TOKEN, ""), ("", "")])
async def test_missing_token_or_channel_skips(token, channel):
    api = SlackApi()
    slack, http = _client(api, token, channel)
    async with http:
        assert slack.enabled is False
        assert await slack.post_alert(_summary("new")) is None
        assert await slack.post_progress("111.222", _summary("new"), Stage.RECEIVE, Outcome.DONE, "x") is False
    assert api.calls == []
