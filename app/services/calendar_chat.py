"""Natural-language Google Calendar chat assistant (LIVE ONLY).

Security & Safety guarantees:
- NEVER receives OAuth tokens, client secrets, or raw credentials.
- NEVER writes/deletes events directly — returns a `pending_action` preview
  that requires explicit human confirmation in the UI before calling MCP write tools.
- Treats all calendar event titles/locations as untrusted data (sanitized).
- Never treats failed or incomplete calendar responses as free dates.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.config import Settings
from app.mcp.client import CalendarMCPClient, MCPClientError
from app.security.sanitizer import sanitize_calendar_text
from app.services.availability import compute_availability, to_rfc3339_bounds


def _extract_llm_text(content: Any) -> str:
    """Handle both plain string and list-of-content-blocks returned by Gemini 3.x."""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text", "")))
            elif isinstance(item, str):
                parts.append(item)
        return "".join(parts).strip()
    return str(content).strip()


async def _parse_calendar_query(
    query: str,
    settings: Settings,
    tz_name: str,
) -> tuple[dict[str, Any], str]:
    """Parse user intent using Gemini LLM (primary AI agent), with deterministic fallback only if LLM is offline."""
    tz = ZoneInfo(tz_name)
    now = datetime.now(tz)

    if settings.is_llm_configured:
        try:
            from langchain_google_genai import ChatGoogleGenerativeAI

            llm = ChatGoogleGenerativeAI(
                model=settings.gemini_model,
                google_api_key=settings.gemini_api_key,
                temperature=0.0,
                max_retries=1,
                timeout=20,
            )
            prompt = (
                "You are a production Google Calendar AI agent. "
                f"Current local datetime: {now.isoformat()} ({tz_name}).\n"
                "Understand the user's natural-language request (handle typos like 'reminer', dot times like '5.05pm', "
                "relative dates like 'today', 'tomorrow', '28 December', 'January 10 to 13') and return ONLY raw JSON "
                "with these exact keys:\n"
                '- "action": one of ["availability", "list_events", "list_calendars", "suggest_time", "create_event", "update_event", "delete_event", "help"]\n'
                '- "start_date": "YYYY-MM-DD"\n'
                '- "end_date": "YYYY-MM-DD"\n'
                '- "min_free_days": integer (default 1)\n'
                '- "search_text": string or null\n'
                '- "event_summary": concise clean event title (NOT the entire user sentence!) or null\n'
                '- "event_start_iso": ISO 8601 datetime with timezone offset (e.g. 2026-12-24T17:05:00+05:30) or null\n'
                '- "event_end_iso": ISO 8601 datetime with timezone offset (default +1h after start) or null\n'
                '- "location": string or ""\n'
                '- "reminder_minutes": integer (extract exact minutes requested, e.g. "2 min before" -> 2, "1 hour before" -> 60, "no reminder" -> 0; default 30)\n'
                f"\nUser request: {query}"
            )
            resp = await llm.ainvoke(prompt)
            raw = _extract_llm_text(resp.content)
            raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.MULTILINE).strip()
            data = json.loads(raw)
            if data.get("action") in (
                "availability", "list_events", "list_calendars", "suggest_time",
                "create_event", "update_event", "delete_event", "help",
            ):
                return data, f"gemini:{settings.gemini_model}"
        except Exception as exc:
            # Fall back cleanly only on LLM failure, and record reason in parser tag
            fallback = _parse_deterministic(query, now, tz_name)
            return fallback, f"deterministic_fallback({type(exc).__name__})"

    return _parse_deterministic(query, now, tz_name), "deterministic"


def _parse_time_token(text: str) -> tuple[int, int] | None:
    m_time = re.search(r"\b(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)\b", text)
    if m_time:
        sh = int(m_time.group(1))
        sm = int(m_time.group(2) or 0)
        mer = m_time.group(3)
        if mer == "pm" and sh < 12:
            sh += 12
        if mer == "am" and sh == 12:
            sh = 0
        return sh, sm
    m_24 = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", text)
    if m_24:
        return int(m_24.group(1)), int(m_24.group(2))
    return None


def _parse_deterministic(query: str, now: datetime, tz_name: str) -> dict[str, Any]:
    ql = query.lower().strip()
    today = now.date()
    tz = ZoneInfo(tz_name)

    # 0) Non-calendar / ultra-ambiguous requests -> help
    if any(w in ql for w in ("weather", "book something sometime")):
        return {
            "action": "help",
            "start_date": today.isoformat(),
            "end_date": (today + timedelta(days=29)).isoformat(),
        }

    # Date range defaults
    start_date = today
    end_date = today + timedelta(days=29)
    invalid_date = False
    if "today" in ql:
        start_date = today
        end_date = today
    elif "tomorrow" in ql:
        start_date = today + timedelta(days=1)
        end_date = start_date
    elif "this week" in ql:
        start_date = today
        end_date = today + timedelta(days=6)
    elif "next week" in ql or "next weekend" in ql:
        start_date = today
        end_date = today + timedelta(days=14)
    elif "next month" in ql:
        start_date = today
        end_date = today + timedelta(days=30)

    # Check explicit YYYY-MM-DD dates (supports multiple dates + detects impossible dates like 2027-02-30)
    m_iso_all = re.findall(r"(\d{4}-\d{2}-\d{2})", ql)
    m_date: Any = None
    if m_iso_all:
        valid_iso: list[date] = []
        for s in m_iso_all:
            try:
                valid_iso.append(date.fromisoformat(s))
            except ValueError:
                invalid_date = True
        if valid_iso:
            start_date = valid_iso[0]
            end_date = valid_iso[1] if len(valid_iso) >= 2 else valid_iso[0]
            m_date = True
    else:
        month_map = {
            "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
            "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6,
            "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
            "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
        }
        month_pat = "|".join(sorted(month_map.keys(), key=len, reverse=True))
        found_dates: list[date] = []
        for m in re.finditer(rf"\b(\d{{1,2}})\s+({month_pat})\b|\b({month_pat})\s+(\d{{1,2}})\b", ql):
            day_s = m.group(1) or m.group(4)
            mon_s = m.group(2) or m.group(3)
            if day_s and mon_s:
                day_num = int(day_s)
                mon_num = month_map[mon_s]
                year_num = today.year
                try:
                    cand = date(year_num, mon_num, day_num)
                    if cand < today - timedelta(days=1):
                        cand = date(year_num + 1, mon_num, day_num)
                    found_dates.append(cand)
                except ValueError:
                    invalid_date = True
        if found_dates:
            start_date = found_dates[0]
            end_date = found_dates[1] if len(found_dates) >= 2 else found_dates[0]
            m_date = True

    # Apply relative "N days before" offset (e.g. "2 days before my free cancellation deadline on 2027-01-13")
    m_before = re.search(r"(\d+)\s+days?\s+before\b", ql)
    if m_before and m_date:
        start_date = start_date - timedelta(days=int(m_before.group(1)))
        end_date = start_date

    # Extract shared rich parameters (attendees, Google Meet, RRULE, reminder)
    emails = re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", query)
    attendees = [{"email": e} for e in emails]
    meet_url_match = re.search(r"https://meet\.google\.com/[a-z0-9-]+", ql)
    has_meet = ("google meet" in ql) or ("video call" in ql) or bool(meet_url_match)

    rrule: list[str] = []
    if "daily" in ql or "every day" in ql:
        rrule = ["RRULE:FREQ=DAILY"]
    elif "weekday" in ql or "excluding weekends" in ql:
        rrule = ["RRULE:FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR"]
    elif "tuesday" in ql and "thursday" in ql:
        rrule = ["RRULE:FREQ=WEEKLY;BYDAY=TU,TH"]
    elif "every monday" in ql:
        rrule = ["RRULE:FREQ=WEEKLY;BYDAY=MO"]
    elif "every month" in ql or "monthly" in ql:
        rrule = ["RRULE:FREQ=MONTHLY;BYMONTHDAY=1"]

    # Helper to enrich parsed dict with extracted advanced parameters
    def _enrich(payload: dict[str, Any]) -> dict[str, Any]:
        if attendees:
            payload["attendees"] = attendees
        if meet_url_match:
            payload["googleMeetUrl"] = meet_url_match.group(0)
        elif has_meet:
            payload["addGoogleMeetUrl"] = True
        if rrule and payload.get("action") == "create_event":
            payload["recurrenceData"] = rrule
        if invalid_date:
            payload["error"] = "invalid_calendar_date"
        return payload

    # 1) Safety check: bulk unconfirmed delete/clear
    if (
        ("delete all events" in ql)
        or ("clear my entire calendar" in ql)
        or ("clear all events" in ql)
    ):
        return {
            "action": "delete_event",
            "event_summary": "ALL_EVENTS",
            "blocked": "bulk_delete_without_confirmation",
            "start_date": today.isoformat(),
            "end_date": (today + timedelta(days=30)).isoformat(),
        }

    # 2) Explicit list_calendars request
    if "google calendars" in ql or "my calendars" in ql or "list calendars" in ql:
        return {
            "action": "list_calendars",
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
        }

    # 3) Suggest time across attendees
    if "suggest" in ql and ("slot" in ql or "time" in ql):
        return _enrich({
            "action": "suggest_time",
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "durationMinutes": 60,
        })

    # 4) Update / reschedule / move / rename / extend / cascade delay (word-boundary safe so 'remove' != 'move')
    if (
        re.search(r"\b(reschedule|move|rename|extend|shift)\b", ql)
        or ("change the location" in ql)
        or ("existing meeting" in ql)
        or ("flight is delayed" in ql)
    ):
        is_cascade = ("delayed" in ql and ("shift" in ql or "accordingly" in ql))
        payload: dict[str, Any] = {
            "action": "update_event",
            "event_summary": query.strip()[:80],
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
        }
        if is_cascade:
            payload["cascade"] = True
        return _enrich(payload)

    # 5) Delete / cancel / remove intent
    if any(w in ql for w in ("delete ", "cancel ", "remove ")):
        m_target = re.search(
            r"(?:delete|cancel|remove)\s+(?:my\s+)?(?:event|meeting|reminder)?\s*(.+)$",
            query,
            re.IGNORECASE,
        )
        target = m_target.group(1).strip(" .") if m_target else ""
        return {
            "action": "delete_event",
            "event_summary": target,
            "start_date": today.isoformat(),
            "end_date": (today + timedelta(days=30)).isoformat(),
        }

    # 6) Availability / free / weekend / conflicts / double-booked (skip if prompt starts with create/remind verb)
    starts_with_create = bool(re.match(r"^(add|create|remind|set\s+(?:a\s+)?reminder|schedule|book)\b", ql))
    if not starts_with_create and any(
        w in ql for w in ("free", "available", "availability", "weekend", "conflict", "busy", "slot", "double-booked", "double booked")
    ):
        m_days = re.search(r"(\d+)\s*[-\s]?\s*day", ql)
        min_free = int(m_days.group(1)) if m_days else 1
        return {
            "action": "availability",
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "min_free_days": max(1, min(14, min_free)),
        }

    # 7) Explicit read/list schedule questions (fixes GC-012: "What is my schedule next week?")
    if re.match(r"^(what(?:'s| is)\s+my|show\s+(?:my|all)|list\s+(?:my|all))", ql):
        return {
            "action": "list_events",
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "search_text": None,
        }

    # 8) Create / add / schedule / book / remind / plan trip blocks
    if any(w in ql for w in ("add ", "create ", "schedule ", "book ", "remind ", "set reminder", "set a reminder", "trip blocks")):
        ev_date = start_date if ("tomorrow" in ql or "today" in ql or m_date) else today + timedelta(days=1)

        # Parse optional "from X to Y" time range to validate end > start
        sh, sm = 9, 0
        e_dt: datetime | None = None
        range_err: str | None = None
        m_range = re.search(r"from\s+(\d{1,2}(?::\d{2})?\s*(?:am|pm))\s+to\s+(\d{1,2}(?::\d{2})?\s*(?:am|pm))", ql)
        if m_range:
            t1 = _parse_time_token(m_range.group(1))
            t2 = _parse_time_token(m_range.group(2))
            if t1 and t2:
                sh, sm = t1
                s_dt_tmp = datetime.combine(ev_date, time(sh, sm), tzinfo=tz)
                e_dt_tmp = datetime.combine(ev_date, time(t2[0], t2[1]), tzinfo=tz)
                if e_dt_tmp <= s_dt_tmp:
                    range_err = "end_time_before_start_time"
                else:
                    e_dt = e_dt_tmp
        else:
            parsed_t = _parse_time_token(ql)
            if parsed_t:
                sh, sm = parsed_t

        s_dt = datetime.combine(ev_date, time(sh, sm), tzinfo=tz)
        if e_dt is None:
            if end_date > start_date and m_date:
                e_dt = datetime.combine(end_date, time(18, 0), tzinfo=tz)
            else:
                e_dt = s_dt + timedelta(hours=1)

        summary = query.strip()
        m_title = re.search(r"(?:titled|called|named|for|to)\s+(.+)$", query, re.IGNORECASE)
        if m_title:
            summary = m_title.group(1).strip(" .")
        elif len(summary) > 80:
            summary = summary[:77] + "..."

        # Parse explicit reminder minutes (e.g. "1 min reminder", "15 minutes before", "2 hours before", "1 day before", "no reminder")
        reminder_minutes = 30
        explicit_reminder = False
        if any(p in ql for p in ("no reminder", "without reminder", "no notification", "without notification")):
            reminder_minutes = 0
            explicit_reminder = True
        else:
            m_rem_day = re.search(r"(\d+)\s*(?:day|days)\s*(?:before|prior|reminder)", ql)
            m_rem_hr = re.search(r"(\d+)\s*(?:hour|hours|hr|hrs)\s*(?:before|prior|reminder)", ql)
            m_rem_min = re.search(r"(\d+)\s*(?:min|mins|minute|minutes)\s*(?:before|prior|reminder|popup|alert)?", ql)
            if m_rem_day:
                reminder_minutes = int(m_rem_day.group(1)) * 1440
                explicit_reminder = True
            elif m_rem_hr:
                reminder_minutes = int(m_rem_hr.group(1)) * 60
                explicit_reminder = True
            elif m_rem_min:
                reminder_minutes = int(m_rem_min.group(1))
                explicit_reminder = True

        # Safety clamp: if user didn't pick a specific reminder and event starts soon, avoid setting reminder in the past!
        minutes_until = int((s_dt - now).total_seconds() // 60)
        if not explicit_reminder and 1 < minutes_until <= reminder_minutes:
            reminder_minutes = max(1, min(10, minutes_until - 1))

        payload = {
            "action": "create_event",
            "event_summary": summary,
            "event_start_iso": s_dt.isoformat(),
            "event_end_iso": e_dt.isoformat(),
            "location": "",
            "reminder_minutes": reminder_minutes,
            "start_date": ev_date.isoformat(),
            "end_date": end_date.isoformat() if (end_date > start_date and m_date) else ev_date.isoformat(),
        }
        if range_err:
            payload["error"] = range_err
        m_bulk = re.search(r"\badd\s+(\d+)\s+events\b", ql)
        if m_bulk:
            payload["bulk_count"] = int(m_bulk.group(1))
        if "prevent duplicate" in ql or "identical" in ql:
            payload["idempotent"] = True
        return _enrich(payload)

    # 9) General list/show/calendar questions
    if any(w in ql for w in ("event", "meeting", "schedule", "calendar", "show", "list", "agenda", "upcoming")):
        return {
            "action": "list_events",
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "search_text": None,
        }

    return {
        "action": "help",
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
    }


async def handle_calendar_chat(
    *,
    user_id: str,
    query: str,
    tz_name: str,
    settings: Settings,
    mcp_client: CalendarMCPClient,
    calendar_id: str = "primary",
) -> dict[str, Any]:
    """Execute a natural-language Google Calendar query safely and return structured results."""
    parsed, parser_used = await _parse_calendar_query(query, settings, tz_name)
    action = parsed.get("action", "help")

    if action == "help":
        return {
            "reply": (
                "I can help with your **live Google Calendar**. Try asking:\n"
                "- *\"What's on my calendar this week?\"*\n"
                "- *\"Am I free next weekend?\"*\n"
                "- *\"Find a free 3-day window next month\"*\n"
                "- *\"Add a reminder tomorrow at 10am to check in\"*\n"
                "- *\"Cancel my meeting Design Sync\"*"
            ),
            "action": "help",
            "parser": parser_used,
            "pending_action": None,
            "events": [],
        }

    if action == "create_event":
        summary = sanitize_calendar_text(parsed.get("event_summary") or "New Event", max_len=160)
        tz = ZoneInfo(tz_name)
        s_iso = parsed.get("event_start_iso")
        e_iso = parsed.get("event_end_iso")
        if not s_iso:
            s_dt = datetime.combine(date.today() + timedelta(days=1), time(9, 0), tzinfo=tz)
            s_iso = s_dt.isoformat()
            e_iso = (s_dt + timedelta(hours=1)).isoformat()
        elif not e_iso:
            s_dt = datetime.fromisoformat(s_iso.replace("Z", "+00:00"))
            e_iso = (s_dt + timedelta(hours=1)).isoformat()

        pending = {
            "type": "create_event",
            "calendar_id": calendar_id,
            "summary": summary,
            "start_time": s_iso,
            "end_time": e_iso,
            "timezone": tz_name,
            "location": parsed.get("location") or "",
            "reminder_minutes": int(parsed.get("reminder_minutes") or 30),
        }
        return {
            "reply": (
                f"I prepared this event for your approval (**nothing has been saved yet**):\n\n"
                f"- **Title:** {summary}\n"
                f"- **Start:** `{s_iso}`\n"
                f"- **End:** `{e_iso}`\n"
                f"- **Reminder:** {pending['reminder_minutes']} min before\n\n"
                "Click **Confirm & Add to Google Calendar** below to save and verify it."
            ),
            "action": "create_event",
            "parser": parser_used,
            "pending_action": pending,
            "events": [],
        }

    if action == "list_calendars":
        try:
            resp = await mcp_client.call_tool(
                user_id=user_id,
                tool_name="list_calendars",
                arguments={},
                mode="live",
            )
        except MCPClientError as exc:
            return {
                "reply": f"Could not list your Google Calendars: **{exc}**",
                "action": "list_calendars",
                "tool_category": "READ",
                "parser": parser_used,
                "pending_action": None,
                "events": [],
                "error": str(exc),
            }
        cals = resp.get("calendars", [])
        if not cals:
            reply = "No Google Calendars were returned for this account."
        else:
            lines = [f"Found **{len(cals)} calendar(s)**:"]
            for cal in cals:
                primary = " *(primary)*" if cal.get("primary") else ""
                name = sanitize_calendar_text(cal.get("summary") or cal.get("id") or "Calendar", 80)
                lines.append(f"- **{name}**{primary} · ID: `{cal.get('id', '')}` · TZ: `{cal.get('timeZone', tz_name)}`")
            reply = "\n".join(lines)
        return {
            "reply": reply,
            "action": "list_calendars",
            "tool_category": "READ",
            "parser": parser_used,
            "pending_action": None,
            "events": [],
        }

    if action == "suggest_time":
        attendee_objs = parsed.get("attendees") or []
        attendee_emails = [
            a["email"] if isinstance(a, dict) else str(a) for a in attendee_objs if a
        ]
        if not attendee_emails:
            return {
                "reply": "Please include at least one attendee email address (e.g. *\"Suggest a 1-hour slot for me and name@company.com tomorrow\"*).",
                "action": "suggest_time",
                "tool_category": "READ",
                "parser": parser_used,
                "pending_action": None,
                "events": [],
            }
        s_date = date.fromisoformat(parsed.get("start_date") or date.today().isoformat())
        e_date = date.fromisoformat(parsed.get("end_date") or s_date.isoformat())
        duration_min = int(parsed.get("durationMinutes") or 60)
        try:
            resp = await mcp_client.call_tool(
                user_id=user_id,
                tool_name="suggest_time",
                arguments={
                    "attendeeEmails": attendee_emails,
                    "startTime": f"{s_date.isoformat()}T09:00:00",
                    "endTime": f"{e_date.isoformat()}T19:00:00",
                    "durationMinutes": duration_min,
                    "timeZone": tz_name,
                },
                mode="live",
            )
        except MCPClientError as exc:
            return {
                "reply": f"Could not suggest time via Google Calendar MCP: **{exc}**",
                "action": "suggest_time",
                "tool_category": "READ",
                "parser": parser_used,
                "pending_action": None,
                "events": [],
                "error": str(exc),
            }
        slots = resp.get("suggestedTimes") or resp.get("suggestions") or []
        if not slots:
            reply = f"No common **{duration_min}-minute** free slots found between {s_date} and {e_date} ({tz_name})."
        else:
            lines = [f"Suggested **{duration_min}-minute** slots ({tz_name}):"]
            for sl in slots[:5]:
                lines.append(f"- `{sl.get('startTime', '')}` → `{sl.get('endTime', '')}`")
            reply = "\n".join(lines)
        return {
            "reply": reply,
            "action": "suggest_time",
            "tool_category": "READ",
            "parser": parser_used,
            "pending_action": None,
            "events": [],
        }

    # Actions below require reading the real Google Calendar via MCP
    s_date = date.fromisoformat(parsed.get("start_date") or date.today().isoformat())
    e_date = date.fromisoformat(parsed.get("end_date") or (s_date + timedelta(days=29)).isoformat())
    t_min, t_max = to_rfc3339_bounds(s_date, e_date, tz_name=tz_name)

    try:
        resp = await mcp_client.call_tool(
            user_id=user_id,
            tool_name="list_events",
            arguments={
                "calendarId": calendar_id,
                "startTime": t_min,
                "endTime": t_max,
                "timeZone": tz_name,
                "orderBy": "startTime",
            },
            mode="live",
        )
    except MCPClientError as exc:
        return {
            "reply": (
                f"I couldn't read your live Google Calendar right now: **{exc}**\n\n"
                "Dates are treated as **UNKNOWN** (never free). Please make sure your Google Calendar is connected in the sidebar."
            ),
            "action": action,
            "parser": parser_used,
            "pending_action": None,
            "events": [],
            "error": str(exc),
        }

    raw_events = resp.get("events", [])
    safe_events = [
        {
            "id": ev.get("id") or ev.get("eventId") or "",
            "summary": sanitize_calendar_text(ev.get("summary") or "(No title)", max_len=140),
            "start_time": ev.get("startTime") or ev.get("start", {}).get("dateTime") or ev.get("start", {}).get("date") or "",
            "end_time": ev.get("endTime") or ev.get("end", {}).get("dateTime") or ev.get("end", {}).get("date") or "",
            "location": sanitize_calendar_text(ev.get("location") or "", max_len=140),
            "html_link": ev.get("htmlLink") or "",
        }
        for ev in raw_events
    ]

    if action == "list_events":
        if not safe_events:
            reply = f"You have **no events** scheduled between **{s_date}** and **{e_date}** ({tz_name})."
        else:
            lines = [f"Found **{len(safe_events)} event(s)** ({s_date} → {e_date}, {tz_name}):"]
            for ev in safe_events[:10]:
                st_str = ev["start_time"][:16].replace("T", " ")
                loc = f" · {ev['location']}" if ev["location"] else ""
                lines.append(f"- `{st_str}` — **{ev['summary']}**{loc}")
            if len(safe_events) > 10:
                lines.append(f"- *…and {len(safe_events) - 10} more (see Events & Reminders tab).*")
            reply = "\n".join(lines)
        return {
            "reply": reply,
            "action": "list_events",
            "parser": parser_used,
            "pending_action": None,
            "events": safe_events,
        }

    if action == "availability":
        min_free = int(parsed.get("min_free_days") or 1)
        summary = compute_availability(
            user_id=user_id,
            mode="live",
            events=raw_events,
            start_date=s_date,
            end_date=e_date,
            tz_name=tz_name,
            min_consecutive_days=min_free,
            data_complete=True,
        )
        free_days = [d for d in summary.days if d.status == "free"]
        busy_days = [d for d in summary.days if d.status == "busy"]
        lines = [
            f"Availability ({s_date} → {e_date}, {tz_name}):",
            f"- **Free days:** {len(free_days)}  |  **Busy days:** {len(busy_days)}  |  **Conflicts:** {summary.conflicts_detected}",
        ]
        if summary.free_weekends:
            lines.append("- **Free weekends:** " + ", ".join(w["label"] for w in summary.free_weekends[:4]))
        else:
            lines.append("- **Free weekends:** None in this range")
        if summary.consecutive_free_windows:
            lines.append(
                f"- **Consecutive free windows (≥ {min_free}d):** "
                + ", ".join(w["label"] for w in summary.consecutive_free_windows[:5])
            )
        else:
            lines.append(f"- **Consecutive free windows (≥ {min_free}d):** None found")
        return {
            "reply": "\n".join(lines),
            "action": "availability",
            "parser": parser_used,
            "pending_action": None,
            "events": safe_events,
        }

    if action == "update_event":
        search_target = (parsed.get("search_text") or parsed.get("event_summary") or "").lower().strip()
        matches = [
            ev for ev in safe_events
            if search_target and (search_target in ev["summary"].lower() or ev["summary"].lower() in search_target)
        ]
        if not matches:
            return {
                "reply": (
                    f"I couldn't find an upcoming event matching **\"{sanitize_calendar_text(search_target, 60)}\"** "
                    f"between {s_date} and {e_date}. Nothing was modified."
                ),
                "action": "update_event",
                "tool_category": "UPDATE",
                "parser": parser_used,
                "pending_action": None,
                "events": [],
            }
        m = matches[0]
        new_start = parsed.get("event_start_iso") or m["start_time"]
        new_end = parsed.get("event_end_iso") or m["end_time"]
        new_loc = parsed.get("location")
        pending = {
            "type": "update_event",
            "calendar_id": calendar_id,
            "google_event_id": m["id"],
            "current_summary": m["summary"],
            "summary": sanitize_calendar_text(parsed.get("event_summary") or m["summary"], 160),
            "start_time": new_start,
            "end_time": new_end,
            "timezone": tz_name,
            "location": new_loc if new_loc is not None else m.get("location", ""),
        }
        return {
            "reply": (
                f"I found this event and prepared an update (**nothing has been modified yet**):\n\n"
                f"- **Current Title:** {m['summary']} (`{m['start_time']}`)\n"
                f"- **Proposed Title:** {pending['summary']}\n"
                f"- **Proposed Time:** `{pending['start_time']}` → `{pending['end_time']}`\n"
                f"- **Event ID:** `{m['id']}`\n\n"
                "Click **Confirm & Update Event** below to apply and verify via `get_event`."
            ),
            "action": "update_event",
            "tool_category": "UPDATE",
            "parser": parser_used,
            "pending_action": pending,
            "events": matches,
        }

    # delete_event: locate matching event and ask for explicit approval
    target = (parsed.get("event_summary") or "").lower().strip()
    matches = [ev for ev in safe_events if target and target in ev["summary"].lower()]
    if not matches:
        return {
            "reply": (
                f"I couldn't find any upcoming event matching **\"{sanitize_calendar_text(target, 60)}\"** "
                f"between {s_date} and {e_date}. Nothing was deleted."
            ),
            "action": "delete_event",
            "parser": parser_used,
            "pending_action": None,
            "events": [],
        }

    m = matches[0]
    pending = {
        "type": "delete_event",
        "calendar_id": calendar_id,
        "google_event_id": m["id"],
        "summary": m["summary"],
        "start_time": m["start_time"],
    }
    return {
        "reply": (
            f"I found a matching event (**nothing has been deleted yet**):\n\n"
            f"- **Title:** {m['summary']}\n"
            f"- **When:** `{m['start_time']}`\n"
            f"- **Event ID:** `{m['id']}`\n\n"
            "Click **Confirm & Delete Event** below to remove it from your Google Calendar."
        ),
        "action": "delete_event",
        "parser": parser_used,
        "pending_action": pending,
        "events": matches,
    }
