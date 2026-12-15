"""Sentry 웹훅 서명 검증.

Sentry는 받은 본문 바이트의 HMAC-SHA256(키: Client Secret)을 hex로
`Sentry-Hook-Signature` 헤더에 넣는다. 파싱 후 다시 직렬화하면 바이트가
달라질 수 있으므로 반드시 원시 본문으로 계산한다.
"""

import hashlib
import hmac

SIGNATURE_HEADER = "sentry-hook-signature"


def compute(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def verify(secret: str, body: bytes, signature: str | None) -> bool:
    """서명이 맞으면 True. 누락, 빈 값, 불일치는 False. 비교는 상수 시간."""
    if not secret or not signature:
        return False
    return hmac.compare_digest(compute(secret, body), signature.strip().lower())
