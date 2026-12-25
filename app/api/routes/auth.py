"""User management and LIVE Google OAuth 2.0 connection routes."""

from __future__ import annotations

from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import RedirectResponse

from app.api.container import AppContainer
from app.db.models import UserCreate
from app.security.oauth import OAuthError

router = APIRouter(tags=["Auth & Users"])


def _c(request: Request) -> AppContainer:
    return request.app.state.container


@router.get("/users")
def list_users(request: Request) -> list[dict]:
    return _c(request).repo.list_users()


@router.post("/users")
def create_user(body: UserCreate, request: Request) -> dict:
    return _c(request).repo.create_or_get_user(
        email=body.email.strip().lower(),
        display_name=body.display_name.strip(),
        tz=body.timezone,
    )


@router.get("/auth/status")
def auth_status(request: Request, user_id: str = Query(...)) -> dict:
    c = _c(request)
    return c.repo.get_public_connection_status(user_id, default_mode="live")


@router.get("/auth/google/start")
def google_oauth_start(
    request: Request,
    user_id: str = Query(...),
    redirect_after: str | None = Query(default=None),
) -> dict:
    c = _c(request)
    user = c.repo.get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    try:
        return c.oauth.create_authorization_url(
            user_id=user_id,
            redirect_after=redirect_after or c.settings.streamlit_url,
        )
    except OAuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/auth/google/callback")
async def google_oauth_callback(
    request: Request,
    state: str = Query(...),
    code: str | None = Query(default=None),
    error: str | None = Query(default=None),
):
    c = _c(request)
    target = c.settings.streamlit_url.rstrip("/")

    if error:
        try:
            rec = c.oauth.validate_and_consume_state(state)
            c.oauth.mark_permission_denied(rec["user_id"])
            target = (rec.get("redirect_after") or target).rstrip("/")
        except OAuthError:
            pass
        return RedirectResponse(url=f"{target}/?{urlencode({'oauth': 'denied', 'reason': error})}")

    if not code:
        return RedirectResponse(url=f"{target}/?{urlencode({'oauth': 'error', 'reason': 'missing_code'})}")

    try:
        status = await c.oauth.exchange_code(code=code, state=state)
        params = {"oauth": "connected", "user_id": status["user_id"]}
        return RedirectResponse(url=f"{target}/?{urlencode(params)}")
    except OAuthError as exc:
        return RedirectResponse(url=f"{target}/?{urlencode({'oauth': 'error', 'reason': str(exc)})}")


@router.post("/auth/disconnect")
async def disconnect_google(request: Request, user_id: str = Query(...)) -> dict:
    return await _c(request).oauth.revoke_and_disconnect(user_id)
