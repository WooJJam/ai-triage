"""구조화 로그. stdout에 JSON 한 줄씩 쓰고 `docker compose logs`로 본다.

structlog 로거와 표준 logging(uvicorn 접근 로그 포함)이 같은 JSON 형식으로 나간다.
원본 본문, 헤더 전체, 서명 값, Secret은 키 이름으로 걸러 가린다.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Mapping
from typing import Any

import structlog

# 1단계 이벤트 이름
WEBHOOK_RECEIVED = "webhook_received"
WEBHOOK_IGNORED = "webhook_ignored"
SIGNATURE_FAILED = "signature_failed"
STORE_FAILED = "store_failed"
SLACK_FAILED = "slack_failed"
SLACK_SKIPPED = "slack_skipped"
SLACK_TS_SAVE_FAILED = "slack_ts_save_failed"

REDACTED = "[REDACTED]"

# 키 이름(소문자, '-'는 '_'로 바꾼 뒤)이 정확히 같으면 가린다
_FORBIDDEN_KEYS = frozenset(
    {
        "body",
        "raw_body",
        "request_body",
        "payload",
        "headers",
        "raw_headers",
        "authorization",
        "cookie",
        "token",
    }
)
# 키 이름에 들어 있으면 가린다
_FORBIDDEN_PARTS = ("signature", "secret", "password")
# token은 비용 필드(token_count, tokens_used)와 겹치므로 끝나는 모양으로만 가린다
_FORBIDDEN_SUFFIXES = ("_token", "authtoken")

_UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")
# httpx는 INFO에서 요청마다 URL 전체를 남긴다. 외부 호출 URL이 로그에 쌓이지 않게 WARNING 아래는 끈다
_QUIET_LOGGERS = ("httpx", "httpcore")


def _is_forbidden(key: Any) -> bool:
    if not isinstance(key, str):
        return False
    norm = key.lower().replace("-", "_")
    return (
        norm in _FORBIDDEN_KEYS
        or any(p in norm for p in _FORBIDDEN_PARTS)
        or norm.endswith(_FORBIDDEN_SUFFIXES)
    )


def _scrub(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {k: (REDACTED if _is_forbidden(k) else _scrub(v)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub(v) for v in value]
    return value


def redact_secrets(_logger: Any, _method: str, event_dict: dict[str, Any]) -> dict[str, Any]:
    """금지 키를 가리는 structlog 프로세서. 중첩된 dict와 list도 따라간다."""
    event_dict.pop("color_message", None)  # uvicorn이 붙이는 색 코드 중복 메시지
    return {
        k: (REDACTED if _is_forbidden(k) else _scrub(v)) for k, v in event_dict.items()
    }


def _shared_processors() -> list[Any]:
    return [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.stdlib.ExtraAdder(),
        structlog.processors.TimeStamper(fmt="iso", utc=True, key="timestamp"),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        redact_secrets,
    ]


def configure_logging(level: int | str = logging.INFO, stream: Any = None) -> None:
    """structlog와 표준 logging을 JSON 한 줄 출력으로 맞춘다. 여러 번 불러도 된다."""
    shared = _shared_processors()

    structlog.configure(
        processors=[
            structlog.stdlib.filter_by_level,
            *shared,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=False,
    )

    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            structlog.processors.JSONRenderer(ensure_ascii=False),
        ],
    )

    handler = logging.StreamHandler(stream if stream is not None else sys.stdout)
    handler.setFormatter(formatter)

    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)

    # uvicorn 기본 핸들러를 떼고 루트로 올려 같은 JSON 형식으로 나가게 한다
    for name in _UVICORN_LOGGERS:
        lg = logging.getLogger(name)
        lg.handlers = []
        lg.propagate = True

    for name in _QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    return structlog.stdlib.get_logger(name)
