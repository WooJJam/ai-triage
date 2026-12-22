"""민감정보 마스킹.

예외 메시지와 로그를 Slack, 로그, 모델로 보내기 전에 가린다.
개인정보는 <개인정보>, 인증정보는 <인증정보> 하나로 바꾸고, 종류별 건수는 따로 돌려준다.
규칙(정규식)만 쓴다. 명세: docs/specs/1-receive/masking.md
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field

PII = "<개인정보>"
CREDENTIAL = "<인증정보>"

# 숫자나 영문자 바로 옆에 붙은 값은 다른 값의 일부라 잡지 않는다
_NB = r"(?<![0-9A-Za-z])"
_NA = r"(?![0-9A-Za-z])"

_JWT = re.compile(r"eyJ[\w-]+\.[\w-]+\.[\w-]+")
_BEARER = re.compile(r"(?i)\bbearer\s+[\w.~+/=-]+")
_SECRET_KEYS = r"password|passwd|pwd|token|secret|api[_-]?key|apikey|access[_-]?key|authorization"
_SECRET = re.compile(
    rf"(?i)(?<![0-9A-Za-z])((?:{_SECRET_KEYS})[\"']?\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;&)\]}}]+)"
)
_RRN = re.compile(_NB + r"\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])-?[1-8]\d{6}" + _NA)
_CARD = re.compile(_NB + r"\d(?:[ -]?\d){12,18}" + _NA)
_MOBILE = re.compile(_NB + r"01[016789][-. ]?\d{3,4}[-. ]?\d{4}" + _NA)
_LANDLINE = re.compile(_NB + r"0(?:2|[3-6][1-5]|70)-\d{3,4}-\d{4}" + _NA)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_SIDO = (
    r"(?:서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충북|충남|전북|전남|경북|경남|제주)"
    r"(?:특별시|광역시|특별자치시|특별자치도|도)?"
    r"|(?:충청|전라|경상)(?:남|북)도|전북특별자치도|강원특별자치도|제주특별자치도"
)
_ADDRESS = re.compile(
    rf"(?:{_SIDO})\s+(?:[가-힣]+(?:시|군|구)\s+){{1,2}}[가-힣0-9.]+(?:로|길)\s*\d+(?:-\d+)?"
)


@dataclass(frozen=True)
class Masked:
    text: str
    counts: dict[str, int] = field(default_factory=dict)


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _card_ok(match: re.Match[str]) -> bool:
    digits = re.sub(r"\D", "", match.group(0))
    return 13 <= len(digits) <= 19 and _luhn(digits)


@dataclass(frozen=True)
class _Rule:
    kind: str
    pattern: re.Pattern[str]
    replace: Callable[[re.Match[str]], str]
    accept: Callable[[re.Match[str]], bool] = lambda m: True


# 적용 순서가 곧 우선순위다. 앞에서 가린 부분은 바뀐 글자(<...>)가 되어 뒤 규칙에 걸리지 않는다
_RULES = (
    _Rule("jwt", _JWT, lambda m: CREDENTIAL),
    _Rule("bearer", _BEARER, lambda m: CREDENTIAL),
    _Rule("secret", _SECRET, lambda m: m.group(1) + CREDENTIAL),
    _Rule("rrn", _RRN, lambda m: PII),
    _Rule("card", _CARD, lambda m: PII, _card_ok),
    _Rule("phone", _MOBILE, lambda m: PII),
    _Rule("phone", _LANDLINE, lambda m: PII),
    _Rule("email", _EMAIL, lambda m: PII),
    _Rule("address", _ADDRESS, lambda m: PII),
)


def mask(text: str) -> Masked:
    """민감정보를 가린 문자열과 종류별 건수를 돌려준다."""
    if not text:
        return Masked(text)
    counts: dict[str, int] = {}
    for rule in _RULES:

        def sub(m: re.Match[str], rule: _Rule = rule) -> str:
            if not rule.accept(m):
                return m.group(0)
            counts[rule.kind] = counts.get(rule.kind, 0) + 1
            return rule.replace(m)

        text = rule.pattern.sub(sub, text)
    return Masked(text, counts)
