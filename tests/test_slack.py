import json

import httpx
import pytest

from tests.conftest import SAMPLE_NAMES, load_sample
from triage.config import load_settings
from triage.slack import (
    build_summary,
    format_alert,
    format_store_failure,
    send_alert,
    send_store_failure,
)

RULES = load_settings().sentry_rules
URL = "https://hooks.slack.test/services/T/B/X"
ISSUE_URL = "https://sentry.io/organizations/woojjam-o7/issues/7879549138/"


def _summary(name: str):
    return build_summary(load_sample(name)["raw"], RULES)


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
    assert s.error_location == "SentryWebhookVerificationController.java:17"
    assert s.issue_url == ISSUE_URL


def test_project_falls_back_to_id():
    body = json.loads(load_sample("new")["raw"])
    del body["data"]["event"]["url"]
    s = build_summary(json.dumps(body).encode(), RULES)
    assert s.project == str(body["data"]["event"]["project"])


def test_invalid_body():
    s = build_summary(b"not json", RULES)
    assert s.project is None and s.exception_type is None
    assert "알 수 없음" in format_alert(s)


@pytest.mark.parametrize("name", SAMPLE_NAMES)
def test_message_has_no_original_content(name):
    event = json.loads(load_sample(name)["raw"])["data"]["event"]
    s = _summary(name)
    for text in (format_alert(s), format_store_failure(s)):
        assert event["title"] not in text
        for value in event["exception"]["values"]:
            assert value["value"] not in text
        assert "NDGL-local-verify" not in text


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_send_success():
    sent = []

    def handler(req: httpx.Request):
        sent.append(json.loads(req.content))
        return httpx.Response(200, text="ok")

    s = _summary("new")
    async with _client(handler) as c:
        assert await send_alert(s, URL, client=c) is True
        assert await send_store_failure(s, URL, client=c) is True
    assert "신규" in sent[0]["text"]
    assert "저장에 실패" in sent[1]["text"]


def _raise(exc):
    def handler(req: httpx.Request):
        raise exc("boom", request=req)

    return handler


@pytest.mark.parametrize(
    "handler",
    [
        lambda req: httpx.Response(500),
        lambda req: httpx.Response(404),
        _raise(httpx.ConnectError),
        _raise(httpx.ReadTimeout),
        _raise(httpx.ConnectTimeout),
    ],
    ids=["5xx", "4xx", "connect", "read_timeout", "connect_timeout"],
)
async def test_send_failure_returns_false(handler):
    s = _summary("regression-1")
    async with _client(handler) as c:
        assert await send_alert(s, URL, client=c) is False
        assert await send_store_failure(s, URL, client=c) is False


async def test_no_url_skips():
    called = []

    def handler(req):
        called.append(req)
        return httpx.Response(200)

    s = _summary("new")
    async with _client(handler) as c:
        assert await send_alert(s, "", client=c) is False
        assert await send_store_failure(s, "", client=c) is False
    assert not called


def test_mrkdwn_escaped():
    body = json.loads(load_sample("new")["raw"])
    body["data"]["event"]["exception"]["values"][-1]["type"] = "<!channel> A&B"
    text = format_alert(build_summary(json.dumps(body).encode(), RULES))
    assert "<!channel>" not in text
    assert "&lt;!channel&gt; A&amp;B" in text
