"""Tests for OAuth connection states, availability engine, conflicts, and timezones."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from app.api.container import AppContainer
from app.security.oauth import OAuthError
from app.services.availability import compute_availability


def test_token_encryption_and_disconnect(container: AppContainer) -> None:
    uid = "usr_test_1"
    raw_row = container.repo.get_calendar_connection(uid)
    assert raw_row is not None
    assert raw_row["encrypted_access_token"] != f"test-token-{uid}"
    assert container.oauth.get_valid_access_token(uid) == f"test-token-{uid}"

    container.repo.disconnect_calendar(uid)
    after = container.repo.get_public_connection_status(uid)
    assert after["connected"] is False
    assert after["status"] == "disconnected"
    after_raw = container.repo.get_calendar_connection(uid)
    assert after_raw is not None and after_raw["encrypted_access_token"] is None


def test_permission_denied_state(container: AppContainer) -> None:
    uid = "usr_test_2"
    status = container.oauth.mark_permission_denied(uid)
    assert status["connected"] is False
    assert status["status"] == "permission_denied"
    with pytest.raises(OAuthError):
        container.oauth.get_valid_access_token(uid)


def test_expired_oauth_token_rejected(container: AppContainer) -> None:
    uid = "usr_test_2"
    past = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    container.repo.upsert_calendar_connection(
        user_id=uid,
        mode="live",
        status="connected",
        encrypted_access_token=container.oauth.cipher.encrypt("stale-token"),
        token_expires_at=past,
    )
    with pytest.raises(OAuthError, match="expired"):
        container.oauth.get_valid_access_token(uid)
    status = container.repo.get_public_connection_status(uid)
    assert status["status"] == "expired"
    assert status["connected"] is False


def test_completely_free_calendar_and_consecutive_dates() -> None:
    s = date(2026, 12, 25)  # Friday
    e = date(2026, 12, 29)  # Tuesday (5 days)
    summary = compute_availability(
        user_id="u1",
        mode="demo",
        events=[],
        start_date=s,
        end_date=e,
        tz_name="Asia/Kolkata",
        min_consecutive_days=3,
        data_complete=True,
    )
    assert summary.data_complete is True
    assert all(d.status == "free" for d in summary.days)
    assert len(summary.free_weekends) == 1
    assert len(summary.consecutive_free_windows) == 1
    assert summary.consecutive_free_windows[0]["num_days"] == 5
    assert summary.consecutive_free_windows[0]["includes_weekend"] is True


def test_fully_busy_calendar_has_no_free_windows() -> None:
    s = date(2026, 12, 25)
    e = date(2026, 12, 29)
    events = [
        {
            "summary": "Locked sprint",
            "startTime": f"{(s + timedelta(days=i)).isoformat()}T09:00:00+05:30",
            "endTime": f"{(s + timedelta(days=i)).isoformat()}T18:00:00+05:30",
            "availability": "BUSY",
        }
        for i in range(5)
    ]
    summary = compute_availability(
        user_id="u1",
        mode="demo",
        events=events,
        start_date=s,
        end_date=e,
        tz_name="Asia/Kolkata",
        min_consecutive_days=3,
    )
    assert all(d.status == "busy" for d in summary.days)
    assert summary.free_weekends == []
    assert summary.consecutive_free_windows == []


def test_schedule_conflicts_detected() -> None:
    d = date(2026, 12, 28)
    events = [
        {
            "summary": "Standup",
            "startTime": "2026-12-28T10:00:00+05:30",
            "endTime": "2026-12-28T11:30:00+05:30",
        },
        {
            "summary": "Design Review",
            "startTime": "2026-12-28T11:00:00+05:30",
            "endTime": "2026-12-28T12:00:00+05:30",
        },
    ]
    summary = compute_availability(
        user_id="u1", mode="demo", events=events, start_date=d, end_date=d, tz_name="Asia/Kolkata"
    )
    assert summary.conflicts_detected == 1
    assert summary.days[0].conflict_count == 1
    assert summary.days[0].status == "busy"


def test_failed_or_incomplete_response_never_marked_free() -> None:
    s = date(2026, 12, 25)
    e = date(2026, 12, 27)
    summary = compute_availability(
        user_id="u1",
        mode="demo",
        events=None,
        start_date=s,
        end_date=e,
        data_complete=False,
        error_message="MCP timeout",
    )
    assert summary.data_complete is False
    assert all(d.status == "unknown" for d in summary.days)
    assert summary.consecutive_free_windows == []
    assert summary.free_weekends == []


def test_timezone_handling_shifts_day_boundary() -> None:
    # 2026-12-25 22:00 UTC is 2026-12-26 03:30 IST (Asia/Kolkata)
    events = [
        {
            "summary": "Late UTC Release",
            "startTime": "2026-12-25T22:00:00Z",
            "endTime": "2026-12-25T23:00:00Z",
        }
    ]
    s, e = date(2026, 12, 25), date(2026, 12, 26)
    ist = compute_availability(
        user_id="u1", mode="demo", events=events, start_date=s, end_date=e, tz_name="Asia/Kolkata"
    )
    utc = compute_availability(
        user_id="u1", mode="demo", events=events, start_date=s, end_date=e, tz_name="UTC"
    )
    assert ist.days[0].status == "free" and ist.days[1].status == "busy"
    assert utc.days[0].status == "busy" and utc.days[1].status == "free"
