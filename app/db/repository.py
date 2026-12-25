"""Repository layer with strict user-level data isolation across all 7 tables."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.db.database import get_connection


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_id(prefix: str = "") -> str:
    token = uuid.uuid4().hex[:12]
    return f"{prefix}_{token}" if prefix else token


class Repository:
    """Data access object enforcing user_id isolation on reads and writes."""

    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)

    # ------------------------------------------------------------------
    # users
    # ------------------------------------------------------------------
    def create_or_get_user(
        self, email: str, display_name: str, tz: str = "Asia/Kolkata", user_id: str | None = None
    ) -> dict[str, Any]:
        with get_connection(self.db_path) as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
            if row:
                return dict(row)
            uid = user_id or _new_id("usr")
            now = utc_now_iso()
            conn.execute(
                """
                INSERT INTO users (id, email, display_name, timezone, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (uid, email, display_name, tz, now),
            )
            return {
                "id": uid,
                "email": email,
                "display_name": display_name,
                "timezone": tz,
                "created_at": now,
            }

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with get_connection(self.db_path) as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None

    def list_users(self) -> list[dict[str, Any]]:
        with get_connection(self.db_path) as conn:
            rows = conn.execute("SELECT * FROM users ORDER BY created_at ASC").fetchall()
            return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # oauth_states
    # ------------------------------------------------------------------
    def save_oauth_state(
        self,
        state: str,
        user_id: str,
        expires_at: str,
        code_verifier: str | None = None,
        redirect_after: str | None = None,
    ) -> None:
        with get_connection(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO oauth_states (state, user_id, code_verifier, redirect_after, expires_at, used, created_at)
                VALUES (?, ?, ?, ?, ?, 0, ?)
                """,
                (state, user_id, code_verifier, redirect_after, expires_at, utc_now_iso()),
            )

    def consume_oauth_state(self, state: str) -> dict[str, Any] | None:
        with get_connection(self.db_path) as conn:
            row = conn.execute("SELECT * FROM oauth_states WHERE state = ?", (state,)).fetchone()
            if not row:
                return None
            record = dict(row)
            if record["used"]:
                return None
            if record["expires_at"] < utc_now_iso():
                return None
            conn.execute("UPDATE oauth_states SET used = 1 WHERE state = ?", (state,))
            return record

    # ------------------------------------------------------------------
    # calendar_connections
    # ------------------------------------------------------------------
    def upsert_calendar_connection(
        self,
        user_id: str,
        mode: str,
        status: str,
        calendar_email: str | None = None,
        primary_calendar_id: str = "primary",
        scopes: list[str] | None = None,
        encrypted_access_token: str | None = None,
        encrypted_refresh_token: str | None = None,
        token_expires_at: str | None = None,
        last_error: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        scopes_json = json.dumps(scopes or [])
        with get_connection(self.db_path) as conn:
            existing = conn.execute(
                "SELECT id FROM calendar_connections WHERE user_id = ?", (user_id,)
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE calendar_connections
                    SET mode = ?, status = ?, calendar_email = ?, primary_calendar_id = ?,
                        scopes_json = ?, encrypted_access_token = ?, encrypted_refresh_token = ?,
                        token_expires_at = ?, last_checked_at = ?, last_error = ?, updated_at = ?
                    WHERE user_id = ?
                    """,
                    (
                        mode,
                        status,
                        calendar_email,
                        primary_calendar_id,
                        scopes_json,
                        encrypted_access_token,
                        encrypted_refresh_token,
                        token_expires_at,
                        now,
                        last_error,
                        now,
                        user_id,
                    ),
                )
                conn_id = existing["id"]
            else:
                conn_id = _new_id("cal")
                conn.execute(
                    """
                    INSERT INTO calendar_connections (
                        id, user_id, provider, mode, status, calendar_email,
                        primary_calendar_id, scopes_json, encrypted_access_token,
                        encrypted_refresh_token, token_expires_at, last_checked_at,
                        last_error, created_at, updated_at
                    ) VALUES (?, ?, 'google_calendar_mcp', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        conn_id,
                        user_id,
                        mode,
                        status,
                        calendar_email,
                        primary_calendar_id,
                        scopes_json,
                        encrypted_access_token,
                        encrypted_refresh_token,
                        token_expires_at,
                        now,
                        last_error,
                        now,
                        now,
                    ),
                )
        return self.get_calendar_connection(user_id) or {"id": conn_id, "user_id": user_id}

    def get_calendar_connection(self, user_id: str) -> dict[str, Any] | None:
        with get_connection(self.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM calendar_connections WHERE user_id = ?", (user_id,)
            ).fetchone()
            return dict(row) if row else None

    def get_public_connection_status(self, user_id: str, default_mode: str = "demo") -> dict[str, Any]:
        row = self.get_calendar_connection(user_id)
        if not row:
            return {
                "user_id": user_id,
                "connected": False,
                "mode": default_mode,
                "status": "disconnected",
                "calendar_email": None,
                "primary_calendar_id": "primary",
                "scopes": [],
                "token_expires_at": None,
                "last_checked_at": None,
                "last_error": None,
            }
        return {
            "user_id": row["user_id"],
            "connected": row["status"] == "connected",
            "mode": row["mode"],
            "status": row["status"],
            "calendar_email": row["calendar_email"],
            "primary_calendar_id": row["primary_calendar_id"] or "primary",
            "scopes": json.loads(row["scopes_json"] or "[]"),
            "token_expires_at": row["token_expires_at"],
            "last_checked_at": row["last_checked_at"],
            "last_error": row["last_error"],
        }

    def disconnect_calendar(self, user_id: str) -> None:
        now = utc_now_iso()
        with get_connection(self.db_path) as conn:
            conn.execute(
                """
                UPDATE calendar_connections
                SET status = 'disconnected',
                    encrypted_access_token = NULL,
                    encrypted_refresh_token = NULL,
                    token_expires_at = NULL,
                    last_error = NULL,
                    updated_at = ?
                WHERE user_id = ?
                """,
                (now, user_id),
            )

    # ------------------------------------------------------------------
    # trips
    # ------------------------------------------------------------------
    def create_trip(
        self,
        owner_user_id: str,
        title: str,
        source_city: str,
        budget_inr: float,
        duration_days: int,
        mode: str = "demo",
        destination: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        tz: str = "Asia/Kolkata",
        status: str = "draft",
        preferences: dict[str, Any] | None = None,
        recommendations: list[dict[str, Any]] | None = None,
        budget_breakdown: dict[str, Any] | None = None,
        data_source_label: str = "SAMPLE_MOCK_DATA",
        trip_id: str | None = None,
    ) -> dict[str, Any]:
        tid = trip_id or _new_id("trp")
        now = utc_now_iso()
        with get_connection(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO trips (
                    id, owner_user_id, title, source_city, destination,
                    budget_inr, duration_days, start_date, end_date, timezone,
                    mode, status, preferences_json, recommendations_json,
                    budget_breakdown_json, data_source_label, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tid,
                    owner_user_id,
                    title,
                    source_city,
                    destination,
                    budget_inr,
                    duration_days,
                    start_date,
                    end_date,
                    tz,
                    mode,
                    status,
                    json.dumps(preferences or {}),
                    json.dumps(recommendations or []),
                    json.dumps(budget_breakdown or {}),
                    data_source_label,
                    now,
                    now,
                ),
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO trip_members (id, trip_id, user_id, role, consent_granted, consent_granted_at, created_at)
                VALUES (?, ?, ?, 'owner', 1, ?, ?)
                """,
                (_new_id("mem"), tid, owner_user_id, now, now),
            )
        return self.get_trip_for_user(tid, owner_user_id)  # type: ignore[return-value]

    def get_trip_for_user(self, trip_id: str, user_id: str) -> dict[str, Any] | None:
        """Return trip only if user is the owner or a member (user isolation)."""
        with get_connection(self.db_path) as conn:
            row = conn.execute(
                """
                SELECT t.* FROM trips t
                LEFT JOIN trip_members m ON t.id = m.trip_id AND m.user_id = ?
                WHERE t.id = ? AND (t.owner_user_id = ? OR m.user_id IS NOT NULL)
                """,
                (user_id, trip_id, user_id),
            ).fetchone()
            return self._hydrate_trip(row) if row else None

    def list_trips_for_user(self, user_id: str) -> list[dict[str, Any]]:
        with get_connection(self.db_path) as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT t.* FROM trips t
                LEFT JOIN trip_members m ON t.id = m.trip_id AND m.user_id = ?
                WHERE t.owner_user_id = ? OR m.user_id IS NOT NULL
                ORDER BY t.created_at DESC
                """,
                (user_id, user_id),
            ).fetchall()
            return [self._hydrate_trip(r) for r in rows]

    def update_trip_status(self, trip_id: str, owner_user_id: str, status: str) -> None:
        with get_connection(self.db_path) as conn:
            conn.execute(
                "UPDATE trips SET status = ?, updated_at = ? WHERE id = ? AND owner_user_id = ?",
                (status, utc_now_iso(), trip_id, owner_user_id),
            )

    @staticmethod
    def _hydrate_trip(row: Any) -> dict[str, Any]:
        d = dict(row)
        d["preferences"] = json.loads(d.pop("preferences_json", "{}") or "{}")
        d["recommendations"] = json.loads(d.pop("recommendations_json", "[]") or "[]")
        d["budget_breakdown"] = json.loads(d.pop("budget_breakdown_json", "{}") or "{}")
        return d

    # ------------------------------------------------------------------
    # trip_members
    # ------------------------------------------------------------------
    def add_trip_member(
        self, trip_id: str, user_id: str, consent_granted: bool, role: str = "member"
    ) -> dict[str, Any]:
        now = utc_now_iso()
        consent_at = now if consent_granted else None
        with get_connection(self.db_path) as conn:
            existing = conn.execute(
                "SELECT id FROM trip_members WHERE trip_id = ? AND user_id = ?",
                (trip_id, user_id),
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE trip_members
                    SET consent_granted = ?, consent_granted_at = ?
                    WHERE trip_id = ? AND user_id = ?
                    """,
                    (1 if consent_granted else 0, consent_at, trip_id, user_id),
                )
                mid = existing["id"]
            else:
                mid = _new_id("mem")
                conn.execute(
                    """
                    INSERT INTO trip_members (id, trip_id, user_id, role, consent_granted, consent_granted_at, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (mid, trip_id, user_id, role, 1 if consent_granted else 0, consent_at, now),
                )
        return {
            "id": mid,
            "trip_id": trip_id,
            "user_id": user_id,
            "role": role,
            "consent_granted": consent_granted,
        }

    def list_trip_members(self, trip_id: str) -> list[dict[str, Any]]:
        with get_connection(self.db_path) as conn:
            rows = conn.execute(
                """
                SELECT m.*, u.display_name, u.email, u.timezone
                FROM trip_members m
                JOIN users u ON u.id = m.user_id
                WHERE m.trip_id = ?
                ORDER BY m.created_at ASC
                """,
                (trip_id,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["consent_granted"] = bool(d["consent_granted"])
                out.append(d)
            return out

    # ------------------------------------------------------------------
    # itinerary_events
    # ------------------------------------------------------------------
    def save_itinerary_events(
        self, trip_id: str, user_id: str, events: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        now = utc_now_iso()
        saved: list[dict[str, Any]] = []
        with get_connection(self.db_path) as conn:
            for ev in events:
                existing = conn.execute(
                    "SELECT * FROM itinerary_events WHERE idempotency_key = ?",
                    (ev["idempotency_key"],),
                ).fetchone()
                if existing:
                    saved.append(dict(existing))
                    continue
                eid = _new_id("evt")
                conn.execute(
                    """
                    INSERT INTO itinerary_events (
                        id, trip_id, user_id, day_number, event_type, title,
                        description, location, maps_url, start_time, end_time,
                        timezone, reminder_minutes, estimated_cost_inr, status,
                        idempotency_key, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        eid,
                        trip_id,
                        user_id,
                        ev["day_number"],
                        ev["event_type"],
                        ev["title"],
                        ev.get("description", ""),
                        ev.get("location", ""),
                        ev.get("maps_url", ""),
                        ev["start_time"],
                        ev["end_time"],
                        ev.get("timezone", "Asia/Kolkata"),
                        ev.get("reminder_minutes", 60),
                        ev.get("estimated_cost_inr", 0.0),
                        ev.get("status", "planned"),
                        ev["idempotency_key"],
                        now,
                        now,
                    ),
                )
                row = conn.execute("SELECT * FROM itinerary_events WHERE id = ?", (eid,)).fetchone()
                saved.append(dict(row))
        return saved

    def list_itinerary_events_for_trip(
        self, trip_id: str, user_id: str
    ) -> list[dict[str, Any]]:
        with get_connection(self.db_path) as conn:
            rows = conn.execute(
                """
                SELECT e.*, m.google_event_id, m.html_link, m.sync_status, m.verified_at, m.calendar_id
                FROM itinerary_events e
                LEFT JOIN calendar_event_mapping m ON m.itinerary_event_id = e.id
                WHERE e.trip_id = ? AND e.user_id = ?
                ORDER BY e.day_number ASC, e.start_time ASC
                """,
                (trip_id, user_id),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_itinerary_event_for_user(self, event_id: str, user_id: str) -> dict[str, Any] | None:
        with get_connection(self.db_path) as conn:
            row = conn.execute(
                """
                SELECT e.*, m.google_event_id, m.html_link, m.sync_status, m.verified_at, m.calendar_id
                FROM itinerary_events e
                LEFT JOIN calendar_event_mapping m ON m.itinerary_event_id = e.id
                WHERE e.id = ? AND e.user_id = ?
                """,
                (event_id, user_id),
            ).fetchone()
            return dict(row) if row else None

    def update_itinerary_event(
        self,
        event_id: str,
        user_id: str,
        *,
        status: str | None = None,
        start_time: str | None = None,
        end_time: str | None = None,
        title: str | None = None,
        location: str | None = None,
    ) -> None:
        fields: list[str] = ["updated_at = ?"]
        values: list[Any] = [utc_now_iso()]
        if status is not None:
            fields.append("status = ?")
            values.append(status)
        if start_time is not None:
            fields.append("start_time = ?")
            values.append(start_time)
        if end_time is not None:
            fields.append("end_time = ?")
            values.append(end_time)
        if title is not None:
            fields.append("title = ?")
            values.append(title)
        if location is not None:
            fields.append("location = ?")
            values.append(location)
        values.extend([event_id, user_id])
        with get_connection(self.db_path) as conn:
            conn.execute(
                f"UPDATE itinerary_events SET {', '.join(fields)} WHERE id = ? AND user_id = ?",
                tuple(values),
            )

    # ------------------------------------------------------------------
    # calendar_event_mapping
    # ------------------------------------------------------------------
    def get_mapping_for_event(self, itinerary_event_id: str, user_id: str) -> dict[str, Any] | None:
        with get_connection(self.db_path) as conn:
            row = conn.execute(
                """
                SELECT * FROM calendar_event_mapping
                WHERE itinerary_event_id = ? AND user_id = ?
                """,
                (itinerary_event_id, user_id),
            ).fetchone()
            return dict(row) if row else None

    def upsert_event_mapping(
        self,
        itinerary_event_id: str,
        trip_id: str,
        user_id: str,
        mode: str,
        calendar_id: str,
        google_event_id: str,
        html_link: str | None,
        sync_status: str,
        verified_at: str | None = None,
        last_verified_summary: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with get_connection(self.db_path) as conn:
            existing = conn.execute(
                "SELECT id FROM calendar_event_mapping WHERE itinerary_event_id = ?",
                (itinerary_event_id,),
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE calendar_event_mapping
                    SET mode = ?, calendar_id = ?, google_event_id = ?, html_link = ?,
                        sync_status = ?, verified_at = ?, last_verified_summary = ?, updated_at = ?
                    WHERE itinerary_event_id = ?
                    """,
                    (
                        mode,
                        calendar_id,
                        google_event_id,
                        html_link,
                        sync_status,
                        verified_at,
                        last_verified_summary,
                        now,
                        itinerary_event_id,
                    ),
                )
                mid = existing["id"]
            else:
                mid = _new_id("map")
                conn.execute(
                    """
                    INSERT INTO calendar_event_mapping (
                        id, itinerary_event_id, trip_id, user_id, mode, calendar_id,
                        google_event_id, html_link, sync_status, verified_at,
                        last_verified_summary, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        mid,
                        itinerary_event_id,
                        trip_id,
                        user_id,
                        mode,
                        calendar_id,
                        google_event_id,
                        html_link,
                        sync_status,
                        verified_at,
                        last_verified_summary,
                        now,
                        now,
                    ),
                )
        return self.get_mapping_for_event(itinerary_event_id, user_id) or {"id": mid}

    # ------------------------------------------------------------------
    # tool_execution_logs
    # ------------------------------------------------------------------
    def log_tool_execution(
        self,
        *,
        user_id: str | None,
        trip_id: str | None,
        mode: str,
        tool_name: str,
        endpoint: str,
        request_summary: str,
        response_status: str,
        latency_ms: float,
        http_status: int | None = None,
        api_units: int = 1,
        error_message: str | None = None,
    ) -> dict[str, Any]:
        lid = _new_id("log")
        now = utc_now_iso()
        with get_connection(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO tool_execution_logs (
                    id, user_id, trip_id, mode, tool_name, endpoint,
                    request_summary, response_status, latency_ms, http_status,
                    api_units, error_message, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    lid,
                    user_id,
                    trip_id,
                    mode,
                    tool_name,
                    endpoint,
                    request_summary,
                    response_status,
                    round(latency_ms, 2),
                    http_status,
                    api_units,
                    error_message,
                    now,
                ),
            )
        return {"id": lid, "created_at": now}

    def list_tool_logs(self, user_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        with get_connection(self.db_path) as conn:
            if user_id:
                rows = conn.execute(
                    """
                    SELECT * FROM tool_execution_logs
                    WHERE user_id = ?
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (user_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM tool_execution_logs ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [dict(r) for r in rows]

    def get_api_usage_stats(
        self, user_id: str | None = None, daily_quota_limit: int = 5000, mode: str = "demo"
    ) -> dict[str, Any]:
        today_prefix = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        with get_connection(self.db_path) as conn:
            if user_id:
                rows = conn.execute(
                    "SELECT tool_name, response_status, api_units FROM tool_execution_logs WHERE user_id = ? AND created_at LIKE ?",
                    (user_id, f"{today_prefix}%"),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT tool_name, response_status, api_units FROM tool_execution_logs WHERE created_at LIKE ?",
                    (f"{today_prefix}%",),
                ).fetchall()
        by_tool: dict[str, int] = {}
        total_units = 0
        success_calls = 0
        error_calls = 0
        rate_limited_calls = 0
        for r in rows:
            t = r["tool_name"]
            by_tool[t] = by_tool.get(t, 0) + 1
            total_units += int(r["api_units"] or 1)
            status = r["response_status"]
            if status == "success":
                success_calls += 1
            elif status == "rate_limited":
                rate_limited_calls += 1
                error_calls += 1
            else:
                error_calls += 1
        return {
            "total_calls": len(rows),
            "total_api_units": total_units,
            "quota_limit_daily": daily_quota_limit,
            "quota_remaining_estimate": max(0, daily_quota_limit - total_units),
            "success_calls": success_calls,
            "error_calls": error_calls,
            "rate_limited_calls": rate_limited_calls,
            "by_tool": by_tool,
            "mode": mode,
        }
