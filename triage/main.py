from contextlib import asynccontextmanager

from fastapi import FastAPI

from triage.config import Settings, load_settings
from triage.db import Database
from triage.log import configure_logging
from triage.sentry.webhook import router as sentry_router


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # import 시점이 아니라 앱이 뜰 때 설정한다(uvicorn 기본 로그 설정 뒤)
        configure_logging()
        db = Database(settings.database_url)
        await db.open()
        app.state.db = db
        try:
            yield
        finally:
            await db.close()

    app = FastAPI(title="ai-triage", lifespan=lifespan)
    app.state.settings = settings
    app.include_router(sentry_router)
    return app


app = create_app()
