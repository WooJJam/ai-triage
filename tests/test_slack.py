import json

import httpx
import pytest

from tests.conftest import SAMPLE_NAMES, load_sample
from triage.core.config import load_settings
from triage.notify.slack.client import SlackClient
from triage.notify.slack.message import (
    INITIAL_STATUS,
    Outcome,
    ProgressReply,
    ReplySection,
    Stage,
    build_alert_message,
    build_progress_reply,
    build_status,
    store_failed_reply,
)
from triage.sentry.summary import EXCEPTION_VALUE_MAX, build_summary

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


def _with_value(value: str):
    body = json.loads(load_sample("new")["raw"])
    body["data"]["event"]["exception"]["values"][-1]["value"] = value
    return build_summary(json.dumps(body).encode(), RULES)


def test_exception_value_masked_in_alert():
    s = _with_value("user a@b.com 010-1234-5678 password=pw")
    assert s.exception_value == "user <개인정보> <개인정보> password=<인증정보>"
    for status in (INITIAL_STATUS, build_status(Stage.RECEIVE, Outcome.FAILED)):
        text = json.dumps(build_alert_message(s, status), ensure_ascii=False)
        assert "a@b.com" not in text and "010-1234-5678" not in text and "=pw" not in text


def test_mask_before_truncate():
    # 자른 뒤에 가리면 경계에 걸린 이메일 앞부분이 그대로 남는다
    s = _with_value("x" * (EXCEPTION_VALUE_MAX - 5) + " hong@example.com")
    assert "hong" not in s.exception_value
    assert len(s.exception_value) <= EXCEPTION_VALUE_MAX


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
    assert blocks[0]["text"]["text"] == ":rotating_light: 신규 장애: ndgl"
    assert blocks[1]["text"]["text"] == f"*UnsupportedOperationException*\n>{EXCEPTION_VALUE}"
    assert blocks[2]["type"] == "divider"
    assert _field(message, "환경") == "local-verification"
    assert _field(message, "오류 위치") == "`SentryWebhookVerificationController.java:17`"
    assert _field(message, "이벤트") == f"`{_summary('new').event_id}`"
    assert _field(message, "처리 상태") == INITIAL_STATUS == ":inbox_tray: 접수 중"
    button = next(b for b in blocks if b["type"] == "actions")["elements"][0]
    assert button["text"]["text"] == "Sentry에서 보기" and button["url"] == ISSUE_URL
    assert blocks[-1]["type"] == "context"


def test_alert_message_status_replaced():
    message = build_alert_message(_summary("regression-1"), build_status(Stage.RECEIVE, Outcome.FAILED))
    assert _field(message, "처리 상태") == ":x: 받기 실패 (1/4)"
    assert "재발" in message["text"]
    assert message["attachments"][0]["color"] == "#ECB22E"


@pytest.mark.parametrize(
    ("stage", "outcome", "status"),
    [
        (Stage.RECEIVE, Outcome.DONE, ":hourglass_flowing_sand: 원인 찾는 중 (1/4)"),
        (Stage.ROOT_CAUSE, Outcome.DONE, ":hourglass_flowing_sand: 코드 고치는 중 (2/4)"),
        (Stage.FIX, Outcome.DONE, ":hourglass_flowing_sand: PR 올리는 중 (3/4)"),
        (Stage.DELIVER, Outcome.IN_PROGRESS, ":eyes: PR 검토 대기 (4/4)"),
        (Stage.ROOT_CAUSE, Outcome.FAILED, ":x: 원인 확정 실패 (2/4)"),
        (Stage.ROOT_CAUSE, Outcome.HANDED_OFF, ":raising_hand: 담당자 확인 필요"),
    ],
)
def test_status_text(stage, outcome, status):
    assert build_status(stage, outcome) == status


@pytest.mark.parametrize("name", SAMPLE_NAMES)
def test_message_has_no_original_content(name):
    """예외 메시지 외의 원본(제목, 브레드크럼, 요청, 릴리스)은 넣지 않는다."""
    event = json.loads(load_sample(name)["raw"])["data"]["event"]
    s = _summary(name)
    text = json.dumps(
        [build_alert_message(s, INITIAL_STATUS), build_progress_reply(store_failed_reply("x"))],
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


def test_store_failed_reply_shape():
    reply = build_progress_reply(store_failed_reply("TimeoutError"))
    blocks = _blocks(reply)
    assert reply["text"] == "[1/4] 받기 실패"
    assert reply["attachments"][0]["color"] == "#E01E5A"
    assert [b["type"] for b in blocks] == ["header", "divider", "context", "section", "section"]
    assert blocks[0]["text"]["text"] == ":x: [1/4] 받기 실패"
    assert blocks[3]["text"]["text"].startswith("*시도한 것*\n1. ")
    assert "`TimeoutError`" in blocks[3]["text"]["text"]
    assert blocks[4]["text"]["text"].startswith("*실패 이유*\n• ")


def test_store_failed_reply_outcome_unknown_wording():
    known = build_progress_reply(store_failed_reply("ConnectionRefusedError"))
    unknown = build_progress_reply(store_failed_reply("TimeoutError", outcome_unknown=True))
    # 제목, 색, 블록 구성은 같고 문구만 다르다
    assert unknown["text"] == known["text"] == "[1/4] 받기 실패"
    assert unknown["attachments"][0]["color"] == known["attachments"][0]["color"]
    assert [b["type"] for b in _blocks(unknown)] == [b["type"] for b in _blocks(known)]
    known_text = json.dumps(known, ensure_ascii=False)
    unknown_text = json.dumps(unknown, ensure_ascii=False)
    assert "원본이 남지 않았습니다" in known_text and "확인하지 못했습니다" not in known_text
    assert "원본이 남지 않았습니다" not in unknown_text
    assert "알림 원본이 저장됐는지 확인하지 못했습니다." in unknown_text
    assert "`TimeoutError`" in unknown_text


def test_reply_action_required_note_and_button():
    reply = build_progress_reply(
        ProgressReply(
            stage=Stage.DELIVER,
            outcome=Outcome.IN_PROGRESS,
            summary="PR을 올렸습니다. 검토 후 병합해 주세요.",
            action_required=True,
            sections=(ReplySection("자동 점검 결과", (":white_check_mark: a",)),),
            note="n",
            button=("PR 보기", "https://github.com/x/y/pull/1"),
        )
    )
    blocks = _blocks(reply)
    assert blocks[0]["text"]["text"] == ":hourglass_flowing_sand: [4/4] 반영 진행 중"
    assert blocks[2] == {"type": "section", "text": {"type": "mrkdwn", "text": "*PR을 올렸습니다. 검토 후 병합해 주세요.*"}}
    assert blocks[-2]["elements"][0]["text"] == "참고: n"
    assert blocks[-1]["elements"][0]["url"] == "https://github.com/x/y/pull/1"


def test_handed_off_reply_title():
    reply = build_progress_reply(ProgressReply(Stage.ROOT_CAUSE, Outcome.HANDED_OFF, "x", action_required=True))
    assert reply["text"] == "담당자 확인 필요"
    assert _blocks(reply)[0]["text"]["text"] == ":raising_hand: 담당자 확인 필요"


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
        ok = await slack.post_progress("111.222", _summary("new"), store_failed_reply("TimeoutError"))
    assert ok is True
    (reply_method, reply, _), (update_method, update, _) = api.calls
    assert reply_method == "chat.postMessage" and reply["thread_ts"] == "111.222"
    assert reply["text"] == "[1/4] 받기 실패"
    assert update_method == "chat.update" and update["ts"] == "111.222" and update["channel"] == CHANNEL
    assert _field(update, "처리 상태") == ":x: 받기 실패 (1/4)"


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
        assert await slack.post_progress("111.222", s, store_failed_reply("x")) is False


@pytest.mark.parametrize(("token", "channel"), [("", CHANNEL), (TOKEN, ""), ("", "")])
async def test_missing_token_or_channel_skips(token, channel):
    api = SlackApi()
    slack, http = _client(api, token, channel)
    async with http:
        assert slack.enabled is False
        assert await slack.post_alert(_summary("new")) is None
        assert await slack.post_progress("111.222", _summary("new"), store_failed_reply("x")) is False
    assert api.calls == []
