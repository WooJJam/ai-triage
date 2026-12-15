import pytest

from tests.conftest import SAMPLE_NAMES, load_sample
from triage.sentry.signature import SIGNATURE_HEADER, verify


@pytest.mark.parametrize("name", SAMPLE_NAMES)
def test_sample_signature_ok(sentry_secret, name):
    s = load_sample(name)
    assert verify(sentry_secret, s["raw"], s["headers"][SIGNATURE_HEADER])


@pytest.mark.parametrize("name", SAMPLE_NAMES)
def test_tampered_body_fails(sentry_secret, name):
    s = load_sample(name)
    tampered = s["raw"].replace(b'"triggered"', b'"triggerez"', 1)
    assert tampered != s["raw"]
    assert not verify(sentry_secret, tampered, s["headers"][SIGNATURE_HEADER])


@pytest.mark.parametrize("name", SAMPLE_NAMES)
def test_reserialized_body_fails(sentry_secret, name):
    """파싱 후 다른 형식으로 직렬화하면 바이트가 달라져 실패해야 한다(원시 본문 필수)."""
    import json

    s = load_sample(name)
    pretty = json.dumps(json.loads(s["raw"]), indent=2).encode()
    assert not verify(sentry_secret, pretty, s["headers"][SIGNATURE_HEADER])


def test_wrong_secret_fails():
    s = load_sample("new")
    assert not verify("0" * 64, s["raw"], s["headers"][SIGNATURE_HEADER])


@pytest.mark.parametrize("sig", [None, "", "   ", "abc", "0" * 64])
def test_missing_or_malformed_signature_fails(sentry_secret, sig):
    s = load_sample("new")
    assert not verify(sentry_secret, s["raw"], sig)


def test_empty_secret_fails():
    s = load_sample("new")
    assert not verify("", s["raw"], s["headers"][SIGNATURE_HEADER])
