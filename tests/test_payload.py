import json

import pytest

from tests.conftest import load_sample
from triage.sentry.payload import ERR_INVALID_PAYLOAD, ERR_MISSING_IDENTITY, parse

PROJECT = "4512530460049408"
RULES = {"ai-triage-new": "new", "ai-triage-regression": "regression"}
HEADERS = {"sentry-hook-resource": "event_alert"}


def run(raw: bytes, headers=HEADERS, allowed=frozenset({PROJECT})):
    return parse(raw, headers, allowed_projects=allowed, rules=RULES)


def mutate(name: str, fn) -> bytes:
    body = json.loads(load_sample(name)["raw"])
    fn(body)
    return json.dumps(body).encode()


@pytest.mark.parametrize(
    "name,kind,event_id",
    [
        ("new", "new", "0d8fb130bd0a4a8f960deb6c53399782"),
        ("regression-1", "regression", "ace6829ec7cd4547963171d8f8015195"),
        ("regression-2", "regression", "9cc668558bfa4c449803957ddff9f3d4"),
    ],
)
def test_samples_accepted(name, kind, event_id):
    s = load_sample(name)
    p = run(s["raw"], s["headers"])
    assert p.decision == "accept"
    assert p.error_code is None
    assert (p.source_project, p.event_id, p.trigger_kind) == (PROJECT, event_id, kind)
    assert p.issue_id == "7879549138"
    assert p.environment == "local-verification"
    assert p.release


def test_same_issue_new_and_regression_differ_by_event():
    a = run(load_sample("new")["raw"])
    b = run(load_sample("regression-1")["raw"])
    assert a.issue_id == b.issue_id
    assert a.event_id != b.event_id


@pytest.mark.parametrize("resource", [None, "installation", "issue", "error"])
def test_other_resource_ignored(resource):
    headers = {} if resource is None else {"sentry-hook-resource": resource}
    p = run(load_sample("new")["raw"], headers)
    assert p.decision == "ignore"


def test_project_not_allowed_ignored():
    p = run(load_sample("new")["raw"], allowed=frozenset({"999"}))
    assert (p.decision, p.reason) == ("ignore", "project_not_allowed")


def test_empty_allow_list_ignores_all():
    p = run(load_sample("new")["raw"], allowed=frozenset())
    assert p.decision == "ignore"


def test_unknown_rule_ignored():
    raw = mutate("new", lambda b: b["data"].__setitem__("triggered_rule", "default email rule"))
    assert (run(raw).decision, run(raw).reason) == ("ignore", "unknown_rule")


def test_non_triggered_action_ignored():
    raw = mutate("new", lambda b: b.__setitem__("action", "resolved"))
    assert run(raw).decision == "ignore"


@pytest.mark.parametrize(
    "drop",
    [
        lambda b: b["data"]["event"].pop("event_id"),
        lambda b: b["data"]["event"].pop("project"),
        lambda b: b["data"].pop("triggered_rule"),
        lambda b: b["data"]["event"].__setitem__("event_id", ""),
    ],
)
def test_missing_identity_accepted_with_error(drop):
    p = run(mutate("new", drop))
    assert (p.decision, p.error_code) == ("accept", ERR_MISSING_IDENTITY)


@pytest.mark.parametrize("raw", [b"", b"not json", b"[]", b'{"data": {}}', b'{"data": {"event": "x"}}'])
def test_invalid_payload_accepted_with_error(raw):
    p = run(raw)
    assert (p.decision, p.error_code) == ("accept", ERR_INVALID_PAYLOAD)
