"""FastAPI entrypoint for the clean LIVE Google Calendar MCP Tool."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.container import build_container
from app.api.routes import auth, calendar
from app.config import Settings, get_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.container = build_container(cfg)
        yield

    app = FastAPI(
        title="Google Calendar MCP Tool",
        description=(
            "Clean, live Google Calendar assistant powered by OAuth 2.0 and the official "
            "Google Calendar MCP Server (https://calendarmcp.googleapis.com/mcp/v1)."
        ),
        version="0.2.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.state.container = build_container(cfg)

    app.include_router(auth.router)
    app.include_router(calendar.router)

    @app.get("/health", tags=["System"])
    def health() -> dict:
        return {
            "status": "ok",
            "service": "vero-calendar-mcp-poc",
            "config": app.state.container.settings.safe_public_status(),
        }

    return app


app = create_app()
