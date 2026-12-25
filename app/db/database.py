"""SQLite database initialization and connection management.

Tables:
- users
- calendar_connections
- trips
- trip_members
- itinerary_events
- calendar_event_mapping
- tool_execution_logs
- oauth_states (internal CSRF / OAuth state validation table)
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    display_name TEXT NOT NULL,
    timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS oauth_states (
    state TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    code_verifier TEXT,
    redirect_after TEXT,
    expires_at TEXT NOT NULL,
    used INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS calendar_connections (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL UNIQUE,
    provider TEXT NOT NULL DEFAULT 'google_calendar_mcp',
    mode TEXT NOT NULL CHECK (mode IN ('demo', 'live')),
    status TEXT NOT NULL CHECK (status IN ('connected', 'disconnected', 'expired', 'permission_denied', 'error')),
    calendar_email TEXT,
    primary_calendar_id TEXT DEFAULT 'primary',
    scopes_json TEXT NOT NULL DEFAULT '[]',
    encrypted_access_token TEXT,
    encrypted_refresh_token TEXT,
    token_expires_at TEXT,
    last_checked_at TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS trips (
    id TEXT PRIMARY KEY,
    owner_user_id TEXT NOT NULL,
    title TEXT NOT NULL,
    source_city TEXT NOT NULL,
    destination TEXT,
    budget_inr REAL NOT NULL,
    duration_days INTEGER NOT NULL,
    start_date TEXT,
    end_date TEXT,
    timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata',
    mode TEXT NOT NULL CHECK (mode IN ('demo', 'live')),
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'proposed', 'approved', 'synced', 'cancelled')),
    preferences_json TEXT NOT NULL DEFAULT '{}',
    recommendations_json TEXT NOT NULL DEFAULT '[]',
    budget_breakdown_json TEXT NOT NULL DEFAULT '{}',
    data_source_label TEXT NOT NULL DEFAULT 'SAMPLE_MOCK_DATA',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (owner_user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS trip_members (
    id TEXT PRIMARY KEY,
    trip_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'member' CHECK (role IN ('owner', 'member')),
    consent_granted INTEGER NOT NULL DEFAULT 0,
    consent_granted_at TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (trip_id, user_id),
    FOREIGN KEY (trip_id) REFERENCES trips(id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS itinerary_events (
    id TEXT PRIMARY KEY,
    trip_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    day_number INTEGER NOT NULL,
    event_type TEXT NOT NULL CHECK (event_type IN ('departure', 'arrival', 'hotel_checkin', 'hotel_checkout', 'sightseeing', 'meal', 'other')),
    title TEXT NOT NULL,
    description TEXT,
    location TEXT,
    maps_url TEXT,
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata',
    reminder_minutes INTEGER NOT NULL DEFAULT 60,
    estimated_cost_inr REAL NOT NULL DEFAULT 0.0,
    status TEXT NOT NULL DEFAULT 'planned' CHECK (status IN ('planned', 'approved', 'synced', 'rescheduled', 'cancelled', 'failed')),
    idempotency_key TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (trip_id) REFERENCES trips(id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS calendar_event_mapping (
    id TEXT PRIMARY KEY,
    itinerary_event_id TEXT NOT NULL UNIQUE,
    trip_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('demo', 'live')),
    calendar_id TEXT NOT NULL DEFAULT 'primary',
    google_event_id TEXT NOT NULL,
    html_link TEXT,
    sync_status TEXT NOT NULL CHECK (sync_status IN ('created', 'verified', 'updated', 'deleted', 'failed')),
    verified_at TEXT,
    last_verified_summary TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (user_id, calendar_id, google_event_id),
    FOREIGN KEY (itinerary_event_id) REFERENCES itinerary_events(id) ON DELETE CASCADE,
    FOREIGN KEY (trip_id) REFERENCES trips(id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS tool_execution_logs (
    id TEXT PRIMARY KEY,
    user_id TEXT,
    trip_id TEXT,
    mode TEXT NOT NULL CHECK (mode IN ('demo', 'live')),
    tool_name TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    request_summary TEXT NOT NULL,
    response_status TEXT NOT NULL CHECK (response_status IN ('success', 'error', 'rate_limited', 'permission_denied', 'timeout')),
    latency_ms REAL NOT NULL DEFAULT 0.0,
    http_status INTEGER,
    api_units INTEGER NOT NULL DEFAULT 1,
    error_message TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_trips_owner ON trips(owner_user_id);
CREATE INDEX IF NOT EXISTS idx_itinerary_trip_user ON itinerary_events(trip_id, user_id);
CREATE INDEX IF NOT EXISTS idx_mapping_user ON calendar_event_mapping(user_id);
CREATE INDEX IF NOT EXISTS idx_logs_user_created ON tool_execution_logs(user_id, created_at DESC);
"""


def init_db(db_path: Path | str) -> None:
    """Create all tables and indexes if they do not exist."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(path), timeout=30.0) as conn:
        conn.executescript(SCHEMA_SQL)
        conn.commit()


@contextmanager
def get_connection(db_path: Path | str) -> Iterator[sqlite3.Connection]:
    """Yield a SQLite connection with Row factory and foreign keys enabled."""
    conn = sqlite3.connect(str(db_path), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
