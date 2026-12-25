"""Google OAuth 2.0 helper with state validation, PKCE support, token encryption, and revocation."""

from __future__ import annotations

import base64
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

import httpx

from app.config import Settings
from app.db.repository import Repository
from app.security.crypto import TokenCipher

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v2/userinfo"


class OAuthError(RuntimeError):
    """Raised when OAuth state validation, exchange, or refresh fails."""


class GoogleOAuthService:
    """Manages OAuth 2.0 lifecycle without ever exposing tokens to LLMs or logs."""

    def __init__(self, settings: Settings, repo: Repository):
        self.settings = settings
        self.repo = repo
        self.cipher = TokenCipher(settings.app_secret_key)

    def create_authorization_url(self, user_id: str, redirect_after: str | None = None) -> dict[str, str]:
        """Generate a CSRF-protected OAuth 2.0 authorization URL with PKCE."""
        if not self.settings.is_live_oauth_configured:
            raise OAuthError(
                "Google OAuth credentials are not configured. Set GOOGLE_CLIENT_ID and "
                "GOOGLE_CLIENT_SECRET in .env or use DEMO mode."
            )
        state = secrets.token_urlsafe(32)
        code_verifier = secrets.token_urlsafe(48)
        code_challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode("ascii")).digest())
            .rstrip(b"=")
            .decode("ascii")
        )
        expires_at = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
        self.repo.save_oauth_state(
            state=state,
            user_id=user_id,
            expires_at=expires_at,
            code_verifier=code_verifier,
            redirect_after=redirect_after,
        )
        params = {
            "client_id": self.settings.google_client_id,
            "redirect_uri": self.settings.google_redirect_uri,
            "response_type": "code",
            "scope": " ".join(self.settings.oauth_scopes_list),
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        return {"authorization_url": f"{GOOGLE_AUTH_URL}?{urlencode(params)}", "state": state}

    def validate_and_consume_state(self, state: str) -> dict[str, Any]:
        record = self.repo.consume_oauth_state(state)
        if not record:
            raise OAuthError("Invalid, expired, or already-used OAuth state parameter.")
        return record

    async def exchange_code(self, code: str, state: str) -> dict[str, Any]:
        """Validate state, exchange authorization code for tokens, encrypt and persist them."""
        state_record = self.validate_and_consume_state(state)
        user_id = state_record["user_id"]
        data = {
            "code": code,
            "client_id": self.settings.google_client_id,
            "client_secret": self.settings.google_client_secret,
            "redirect_uri": self.settings.google_redirect_uri,
            "grant_type": "authorization_code",
        }
        if state_record.get("code_verifier"):
            data["code_verifier"] = state_record["code_verifier"]

        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(GOOGLE_TOKEN_URL, data=data)
            if resp.status_code != 200:
                self.repo.upsert_calendar_connection(
                    user_id=user_id,
                    mode="live",
                    status="error",
                    last_error=f"Token exchange failed with HTTP {resp.status_code}",
                )
                raise OAuthError(f"Google token exchange failed (HTTP {resp.status_code}).")
            token_data = resp.json()

            # Best-effort calendar email lookup
            calendar_email = None
            access_token = token_data.get("access_token")
            if access_token:
                uinfo = await client.get(
                    GOOGLE_USERINFO_URL,
                    headers={"Authorization": f"Bearer {access_token}"},
                )
                if uinfo.status_code == 200:
                    calendar_email = uinfo.json().get("email")

        expires_in = int(token_data.get("expires_in", 3600))
        expires_at = (datetime.now(timezone.utc) + timedelta(seconds=expires_in)).isoformat()
        scopes = (token_data.get("scope") or "").split() or self.settings.oauth_scopes_list

        self.repo.upsert_calendar_connection(
            user_id=user_id,
            mode="live",
            status="connected",
            calendar_email=calendar_email,
            primary_calendar_id="primary",
            scopes=scopes,
            encrypted_access_token=self.cipher.encrypt(token_data.get("access_token")),
            encrypted_refresh_token=self.cipher.encrypt(token_data.get("refresh_token")),
            token_expires_at=expires_at,
            last_error=None,
        )
        return self.repo.get_public_connection_status(user_id, default_mode="live")

    def mark_permission_denied(self, user_id: str, state: str | None = None) -> dict[str, Any]:
        if state:
            self.repo.consume_oauth_state(state)
        self.repo.upsert_calendar_connection(
            user_id=user_id,
            mode="live",
            status="permission_denied",
            last_error="User denied Google Calendar permission.",
        )
        return self.repo.get_public_connection_status(user_id, default_mode="live")

    def get_valid_access_token(self, user_id: str) -> str:
        """Decrypt the stored access token; raise OAuthError if missing or expired."""
        conn = self.repo.get_calendar_connection(user_id)
        if not conn or conn["status"] != "connected":
            raise OAuthError("Google Calendar is not connected for this user.")
        if conn["token_expires_at"] and conn["token_expires_at"] <= datetime.now(timezone.utc).isoformat():
            self.repo.upsert_calendar_connection(
                user_id=user_id,
                mode=conn["mode"],
                status="expired",
                calendar_email=conn["calendar_email"],
                primary_calendar_id=conn["primary_calendar_id"] or "primary",
                scopes=[],
                last_error="OAuth access token expired. Please reconnect or refresh.",
            )
            raise OAuthError("OAuth access token expired.")
        token = self.cipher.decrypt(conn["encrypted_access_token"])
        if not token:
            raise OAuthError("No usable OAuth access token stored.")
        return token

    async def revoke_and_disconnect(self, user_id: str) -> dict[str, Any]:
        """Revoke live OAuth token with Google (best-effort) and clear local encrypted tokens."""
        conn = self.repo.get_calendar_connection(user_id)
        if conn and conn["mode"] == "live" and conn["encrypted_access_token"]:
            try:
                token = self.cipher.decrypt(conn["encrypted_access_token"])
                if token:
                    async with httpx.AsyncClient(timeout=10.0) as client:
                        await client.post(GOOGLE_REVOKE_URL, params={"token": token})
            except Exception:
                # Always proceed to delete local tokens even if upstream revoke fails
                pass
        self.repo.disconnect_calendar(user_id)
        return self.repo.get_public_connection_status(user_id, default_mode=self.settings.app_mode)
