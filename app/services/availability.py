"""Deterministic Python Calendar Availability Engine.

Safety guarantee:
- Failed, timed-out, or incomplete calendar responses are ALWAYS marked `unknown`,
  NEVER `free`.
- Supports arbitrary IANA timezones (default: `Asia/Kolkata`).
- Detects free weekends, consecutive free travel windows, and scheduling conflicts.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app.db.models import AvailabilitySummary, DayAvailability
from app.security.sanitizer import sanitize_calendar_text


def _parse_event_dt(value: str | None, default_tz: ZoneInfo) -> datetime | None:
    if not value:
        return None
    normalized = value.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        # Handle date-only all-day strings like "2026-12-25"
        d = date.fromisoformat(normalized[:10])
        return datetime(d.year, d.month, d.day, 0, 0, tzinfo=default_tz)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=default_tz)
    return dt.astimezone(default_tz)


def compute_availability(
    *,
    user_id: str,
    mode: str,
    events: list[dict[str, Any]] | None,
    start_date: date,
    end_date: date,
    tz_name: str = "Asia/Kolkata",
    min_consecutive_days: int = 3,
    data_complete: bool = True,
    error_message: str | None = None,
) -> AvailabilitySummary:
    """Deterministically compute daily availability, free weekends, and consecutive windows."""
    tz = ZoneInfo(tz_name)
    if end_date < start_date:
        start_date, end_date = end_date, start_date

    days: list[DayAvailability] = []
    total_days = (end_date - start_date).days + 1

    # SAFETY RULE: never mark failed/incomplete responses as FREE!
    if not data_complete or events is None:
        for i in range(total_days):
            d = start_date + timedelta(days=i)
            days.append(
                DayAvailability(
                    date=d,
                    weekday=d.strftime("%a"),
                    is_weekend=d.weekday() in (5, 6),
                    status="unknown",
                    conflict_count=0,
                    busy_windows=[],
                    note=error_message or "Calendar response incomplete; treated as unknown.",
                )
            )
        return AvailabilitySummary(
            user_id=user_id,
            mode=mode,  # type: ignore[arg-type]
            timezone=tz_name,
            start_date=start_date,
            end_date=end_date,
            data_complete=False,
            error_message=error_message or "Calendar data unavailable.",
            days=days,
            free_weekends=[],
            consecutive_free_windows=[],
            conflicts_detected=0,
        )

    # Pre-parse events in target timezone
    parsed_events: list[tuple[datetime, datetime, str]] = []
    for ev in events:
        if str(ev.get("availability", "BUSY")).upper() == "FREE":
            continue
        ev_s = _parse_event_dt(ev.get("startTime") or ev.get("start", {}).get("dateTime") or ev.get("start", {}).get("date"), tz)
        ev_e = _parse_event_dt(ev.get("endTime") or ev.get("end", {}).get("dateTime") or ev.get("end", {}).get("date"), tz)
        if not ev_s or not ev_e or ev_e <= ev_s:
            continue
        label = sanitize_calendar_text(ev.get("summary") or "Busy block", max_len=60)
        parsed_events.append((ev_s, ev_e, label))

    conflicts_detected = 0
    for i in range(total_days):
        d = start_date + timedelta(days=i)
        day_start = datetime.combine(d, time(0, 0), tzinfo=tz)
        day_end = day_start + timedelta(days=1)

        busy_windows: list[dict[str, str]] = []
        overlaps: list[tuple[datetime, datetime, str]] = []
        for ev_s, ev_e, label in parsed_events:
            if ev_s < day_end and ev_e > day_start:
                clamped_s = max(ev_s, day_start)
                clamped_e = min(ev_e, day_end)
                overlaps.append((clamped_s, clamped_e, label))
                busy_windows.append(
                    {
                        "start": clamped_s.strftime("%H:%M"),
                        "end": clamped_e.strftime("%H:%M"),
                        "label": label,
                    }
                )

        overlaps.sort(key=lambda x: x[0])
        day_conflicts = 0
        for idx in range(1, len(overlaps)):
            if overlaps[idx][0] < overlaps[idx - 1][1]:
                day_conflicts += 1
        conflicts_detected += day_conflicts

        is_weekend = d.weekday() in (5, 6)
        if not busy_windows:
            status = "free"
            note = "Free all day"
        else:
            status = "busy"
            note = f"{len(busy_windows)} scheduled item(s)"
            if day_conflicts > 0:
                note += f" · {day_conflicts} overlap conflict(s)"

        days.append(
            DayAvailability(
                date=d,
                weekday=d.strftime("%a"),
                is_weekend=is_weekend,
                status=status,  # type: ignore[arg-type]
                conflict_count=day_conflicts,
                busy_windows=busy_windows,
                note=note,
            )
        )

    # Identify free weekends (Sat + Sun both free)
    free_weekends: list[dict[str, Any]] = []
    for i in range(len(days) - 1):
        if (
            days[i].date.weekday() == 5
            and days[i + 1].date.weekday() == 6
            and days[i].status == "free"
            and days[i + 1].status == "free"
        ):
            free_weekends.append(
                {
                    "start_date": days[i].date.isoformat(),
                    "end_date": days[i + 1].date.isoformat(),
                    "label": f"{days[i].date.strftime('%d %b')} – {days[i + 1].date.strftime('%d %b')}",
                }
            )

    # Identify consecutive free windows of length >= min_consecutive_days
    consecutive_windows: list[dict[str, Any]] = []
    run: list[DayAvailability] = []
    for day in days:
        if day.status == "free":
            run.append(day)
        else:
            if len(run) >= min_consecutive_days:
                consecutive_windows.append(_window_dict(run))
            run = []
    if len(run) >= min_consecutive_days:
        consecutive_windows.append(_window_dict(run))

    # Also build exact slices of length `min_consecutive_days` if longer runs exist
    return AvailabilitySummary(
        user_id=user_id,
        mode=mode,  # type: ignore[arg-type]
        timezone=tz_name,
        start_date=start_date,
        end_date=end_date,
        data_complete=True,
        error_message=None,
        days=days,
        free_weekends=free_weekends,
        consecutive_free_windows=consecutive_windows,
        conflicts_detected=conflicts_detected,
    )


def _window_dict(run: list[DayAvailability]) -> dict[str, Any]:
    includes_weekend = any(d.is_weekend for d in run)
    return {
        "start_date": run[0].date.isoformat(),
        "end_date": run[-1].date.isoformat(),
        "num_days": len(run),
        "includes_weekend": includes_weekend,
        "label": f"{run[0].date.strftime('%a %d %b')} – {run[-1].date.strftime('%a %d %b')} ({len(run)}d)",
    }


def date_range_for_timezone(
    tz_name: str = "Asia/Kolkata",
    days_ahead: int = 30,
    anchor: date | None = None,
) -> tuple[date, date]:
    tz = ZoneInfo(tz_name)
    start = anchor or datetime.now(tz).date()
    return start, start + timedelta(days=max(1, days_ahead - 1))


def to_rfc3339_bounds(start_date: date, end_date: date, tz_name: str = "Asia/Kolkata") -> tuple[str, str]:
    tz = ZoneInfo(tz_name)
    s = datetime.combine(start_date, time(0, 0), tzinfo=tz)
    e = datetime.combine(end_date + timedelta(days=1), time(0, 0), tzinfo=tz)
    return s.isoformat(), e.isoformat()
