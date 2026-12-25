"""Shared pytest fixtures creating an isolated SQLite DB per test (no dummy server in app/)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.container import AppContainer, build_container
from app.api.main import create_app
from app.config import Settings


def _seed_test_user(container: AppContainer, uid: str, email: str, name: str) -> None:
    container.repo.create_or_get_user(email=email, display_name=name, tz="Asia/Kolkata", user_id=uid)
    expires_at = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    container.repo.upsert_calendar_connection(
        user_id=uid,
        mode="live",
        status="connected",
        calendar_email=email,
        encrypted_access_token=container.oauth.cipher.encrypt(f"test-token-{uid}"),
        token_expires_at=expires_at,
    )


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    return Settings(
        app_mode="live",
        app_secret_key="test-secret-key-for-fernet-encryption-12345",
        database_path=str(tmp_path / "test_cal.db"),
        google_client_id="test-client-id",
        google_client_secret="test-client-secret",
        gemini_api_key="",
        mcp_max_retries=2,
    )


@pytest.fixture
def container(test_settings: Settings) -> AppContainer:
    c = build_container(test_settings)
    _seed_test_user(c, "usr_test_1", "user1@example.com", "Test User 1")
    _seed_test_user(c, "usr_test_2", "user2@example.com", "Test User 2")
    return c


@pytest.fixture
def client(test_settings: Settings) -> TestClient:
    app = create_app(test_settings)
    _seed_test_user(app.state.container, "usr_test_1", "user1@example.com", "Test User 1")
    with TestClient(app) as tc:
        yield tc
