"""민감정보 마스킹. 명세: docs/specs/1-receive/masking.md"""

import pytest

from triage.core.mask import CREDENTIAL, PII, mask

JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.c2lnbmF0dXJl"
CARD = "4111 1111 1111 1111"  # 룬 검사 통과


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("user hong.gildong+1@example.co.kr not found", "email"),
        ("phone 010-1234-5678 invalid", "phone"),
        ("phone 01012345678 invalid", "phone"),
        ("tel 02-123-4567", "phone"),
        ("tel 031-1234-5678", "phone"),
        ("rrn 900101-1234567", "rrn"),
        ("rrn 9001011234567", "rrn"),
        (f"card {CARD} declined", "card"),
        ("card 4111-1111-1111-1111", "card"),
        ("card 4111111111111111", "card"),
        ("addr 서울특별시 강남구 테헤란로 152 not deliverable", "address"),
        ("addr 경기도 성남시 분당구 판교역로 235", "address"),
        ("addr 서울 마포구 월드컵북로4길 12-3", "address"),
    ],
)
def test_pii_masked(text, kind):
    m = mask(text)
    assert PII in m.text
    assert m.counts == {kind: 1}


def test_credentials_masked():
    m = mask(f"jwt {JWT} and Authorization header Bearer abc.def-123")
    assert JWT not in m.text and "abc.def-123" not in m.text
    assert m.text.count(CREDENTIAL) == 2
    assert m.counts == {"jwt": 1, "bearer": 1}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("login failed password=hunter2 for user", f"login failed password={CREDENTIAL} for user"),
        ("token: abc123", f"token: {CREDENTIAL}"),
        ('{"api_key": "sk-123"}', f'{{"api_key": {CREDENTIAL}}}'),
        ("SECRET='x y z'", f"SECRET={CREDENTIAL}"),
        ("url?access_key=AK1&x=1", f"url?access_key={CREDENTIAL}&x=1"),
    ],
)
def test_secret_keeps_key(text, expected):
    m = mask(text)
    assert m.text == expected
    assert m.counts == {"secret": 1}


@pytest.mark.parametrize(
    "text",
    [
        "order 4111111111111112 not found",  # 룬 검사 실패
        "order id 20261222000123 duplicated",
        "at 2026-12-22 17:25:43.123 KST",
        "SentryWebhookVerificationController.java:17",
        "id 715ee0df-8881-4952-b8df-2fefe6788219",
        "com.yapp.ndgl.application.domains.travel.TravelService",
        "travelId=123 version 3.2.1",
        "Unsupported operation NDGL-local-verify-03",
        "",
    ],
)
def test_non_sensitive_unchanged(text):
    m = mask(text)
    assert m.text == text
    assert m.counts == {}


def test_mixed():
    text = f"user a@b.com 010-1111-2222 card {CARD} password=pw {JWT}"
    m = mask(text)
    for value in ("a@b.com", "010-1111-2222", CARD, "=pw", JWT):
        assert value not in m.text
    assert m.counts == {"email": 1, "phone": 1, "card": 1, "secret": 1, "jwt": 1}


def test_counts_multiple():
    m = mask("a@b.com, c@d.com")
    assert m.text == f"{PII}, {PII}"
    assert m.counts == {"email": 2}


def test_deterministic():
    text = "a@b.com 010-1234-5678"
    assert mask(text) == mask(text)
