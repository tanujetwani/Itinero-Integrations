"""Shared FastAPI application container for the Google Calendar MCP Tool."""

from __future__ import annotations

from dataclasses import dataclass

from app.config import Settings, get_settings
from app.db.database import init_db
from app.db.repository import Repository
from app.mcp.client import CalendarMCPClient
from app.security.oauth import GoogleOAuthService


@dataclass
class AppContainer:
    settings: Settings
    repo: Repository
    oauth: GoogleOAuthService
    mcp_client: CalendarMCPClient


def build_container(
    settings: Settings | None = None,
    *,
    mcp_client: CalendarMCPClient | None = None,
) -> AppContainer:
    """Build LIVE container (allows injecting a test MCP client strictly in pytest)."""
    cfg = settings or get_settings()
    init_db(cfg.resolved_db_path)
    repo = Repository(cfg.resolved_db_path)
    oauth = GoogleOAuthService(cfg, repo)
    client = mcp_client or CalendarMCPClient(cfg, repo, oauth)
    return AppContainer(
        settings=cfg,
        repo=repo,
        oauth=oauth,
        mcp_client=client,
    )
