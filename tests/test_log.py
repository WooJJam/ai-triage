import io
import json
import logging

import pytest

from triage.core import log


@pytest.fixture
def stream():
    buf = io.StringIO()
    log.configure_logging(stream=buf)
    yield buf
    logging.getLogger().handlers = []


def _lines(buf: io.StringIO) -> list[dict]:
    raw = buf.getvalue().splitlines()
    assert raw, "출력 없음"
    return [json.loads(line) for line in raw]


def test_one_json_line_with_required_fields(stream):
    log.get_logger("triage.test").info(
        log.WEBHOOK_RECEIVED, event_id="abc", issue_id="123"
    )
    (rec,) = _lines(stream)
    assert rec["event"] == "webhook_received"
    assert rec["level"] == "info"
    assert rec["timestamp"].endswith("Z") and "T" in rec["timestamp"]
    assert rec["event_id"] == "abc"
    assert rec["issue_id"] == "123"


def test_multiline_value_stays_one_line(stream):
    log.get_logger().warning(log.STORE_FAILED, error="line1\nline2")
    raw = stream.getvalue()
    assert raw.count("\n") == 1
    assert json.loads(raw)["error"] == "line1\nline2"


def test_event_name_constants():
    assert {
        log.WEBHOOK_RECEIVED,
        log.WEBHOOK_IGNORED,
        log.SIGNATURE_FAILED,
        log.STORE_FAILED,
        log.SLACK_FAILED,
    } == {
        "webhook_received",
        "webhook_ignored",
        "signature_failed",
        "store_failed",
        "slack_failed",
    }


def test_forbidden_keys_redacted(stream):
    log.get_logger().info(
        log.SIGNATURE_FAILED,
        raw_body=b'{"secret":1}',
        body="원본",
        headers={"Sentry-Hook-Signature": "deadbeef"},
        signature="deadbeef",
        sentry_hook_signature="deadbeef",
        client_secret="s3cr3t",
        project="ndgl",
        detail={"Sentry-Hook-Signature": "deadbeef", "ok": 1, "items": [{"secret": "x"}]},
    )
    out = stream.getvalue()
    for leaked in ("deadbeef", "s3cr3t", "원본"):
        assert leaked not in out
    (rec,) = _lines(stream)
    for key in ("raw_body", "body", "headers", "signature", "sentry_hook_signature", "client_secret"):
        assert rec[key] == log.REDACTED
    assert rec["project"] == "ndgl"
    assert rec["detail"]["Sentry-Hook-Signature"] == log.REDACTED
    assert rec["detail"]["ok"] == 1
    assert rec["detail"]["items"][0]["secret"] == log.REDACTED


def test_stdlib_and_uvicorn_logs_are_json(stream):
    logging.getLogger("uvicorn.access").info(
        '%s - "%s %s HTTP/%s" %d', "127.0.0.1:5000", "POST", "/webhooks/sentry", "1.1", 202
    )
    logging.getLogger("other").error("boom", extra={"secret": "x"})
    access, other = _lines(stream)
    assert access["logger"] == "uvicorn.access"
    assert access["level"] == "info"
    assert "POST /webhooks/sentry" in access["event"]
    assert other["level"] == "error"
    assert other["secret"] == log.REDACTED


def test_token_cost_fields_not_redacted(stream):
    log.get_logger().info("cost", token_count=10, tokens_used=20, auth_token="t0k", NGROK_AUTHTOKEN="t1k")
    (rec,) = _lines(stream)
    assert rec["token_count"] == 10 and rec["tokens_used"] == 20
    assert rec["auth_token"] == log.REDACTED and rec["NGROK_AUTHTOKEN"] == log.REDACTED
