"""환경 변수 설정."""

import os
from dataclasses import dataclass, field


def _csv(value: str) -> frozenset[str]:
    return frozenset(v.strip() for v in value.split(",") if v.strip())


@dataclass(frozen=True)
class Settings:
    sentry_client_secret: str = ""
    # 허용한 Sentry 프로젝트 ID(data.event.project). 비우면 모두 거른다
    sentry_allowed_projects: frozenset[str] = field(default_factory=frozenset)
    # 알림 규칙 이름 → trigger_kind
    sentry_rules: dict[str, str] = field(default_factory=dict)
    database_url: str = ""
    # 둘 중 하나라도 비면 Slack을 보내지 않는다
    slack_bot_token: str = ""
    slack_channel_id: str = ""


def load_settings() -> Settings:
    env = os.environ
    return Settings(
        sentry_client_secret=env.get("SENTRY_CLIENT_SECRET", ""),
        sentry_allowed_projects=_csv(env.get("SENTRY_ALLOWED_PROJECTS", "")),
        sentry_rules={
            env.get("SENTRY_RULE_NEW", "ai-triage-new"): "new",
            env.get("SENTRY_RULE_REGRESSION", "ai-triage-regression"): "regression",
        },
        database_url=env.get("DATABASE_URL", ""),
        slack_bot_token=env.get("SLACK_BOT_TOKEN", ""),
        slack_channel_id=env.get("SLACK_CHANNEL_ID", ""),
    )
