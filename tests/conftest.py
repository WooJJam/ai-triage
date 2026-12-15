import json
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SAMPLE_DIR = ROOT / "samples" / "sentry-webhook"
SAMPLE_NAMES = ["new", "regression-1", "regression-2"]


def load_sample(name: str) -> dict:
    """샘플을 읽어 원시 본문(bytes)과 헤더를 돌려준다.

    raw_body가 없는 샘플은 Sentry가 보내는 형식(공백 없는 JSON)으로 다시 만든다.
    """
    data = json.loads((SAMPLE_DIR / f"{name}.json").read_text())
    if "raw_body" in data:
        raw = data["raw_body"].encode()
    else:
        raw = json.dumps(data["body"], separators=(",", ":")).encode()
    return {"raw": raw, "headers": data["headers"]}


def _read_env_file(key: str) -> str | None:
    env = ROOT / ".env"
    if not env.exists():
        return None
    for line in env.read_text().splitlines():
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1].strip()
    return None


@pytest.fixture(scope="session")
def sentry_secret() -> str:
    secret = os.environ.get("SENTRY_CLIENT_SECRET") or _read_env_file("SENTRY_CLIENT_SECRET")
    if not secret:
        pytest.skip("SENTRY_CLIENT_SECRET 없음")
    return secret
