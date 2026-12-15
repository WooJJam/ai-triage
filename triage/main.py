from fastapi import FastAPI

from triage.log import configure_logging

configure_logging()

app = FastAPI(title="ai-triage")
