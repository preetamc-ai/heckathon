"""OnboardMate API server.

Run:  uvicorn app.main:app --port 8000 --reload
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api.routes import router
from .config import get_settings
from .db import init_db
from .orchestration.factory import create_orchestrator
from .seed import seed_users

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    seed_users(quiet=True)
    app.state.orchestrator = await create_orchestrator(persistent=getattr(app.state, "persistent_checkpoints", True))
    try:
        yield
    finally:
        await app.state.orchestrator.close()


def create_app(persistent_checkpoints: bool = True) -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="OnboardMate API", version="1.0.0", lifespan=lifespan)
    app.state.persistent_checkpoints = persistent_checkpoints
    app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
                       allow_credentials=False, allow_methods=["*"], allow_headers=["*"])
    app.include_router(router)
    return app


app = create_app()
