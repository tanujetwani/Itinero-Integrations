"""Clean LIVE Google Calendar & MCP tool routes.

All write operations (create, update, delete) require explicit `human_confirmed=True`
and verify writes via a separate `get_event` read.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any
from urllib.parse import quote_plus

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.api.container import AppContainer
from app.mcp.client import HumanApprovalRequiredError, MCPClientError
from app.security.sanitizer import sanitize_calendar_text
from app.services.availability import (
    compute_availability,
    date_range_for_timezone,
    to_rfc3339_bounds,
)
from app.services.calendar_chat import handle_calendar_chat

router = APIRouter(tags=["Google Calendar"])


class ChatQueryBody(BaseModel):
    user_id: str
    message: str = Field(min_length=1, max_length=1000)
    timezone: str = "Asia/Kolkata"
    calendar_id: str = "primary"


@router.post("/calendar/chat")
async def calendar_chat(body: ChatQueryBody, request: Request) -> dict:
    c = _c(request)
    if not c.repo.get_user(body.user_id):
        raise HTTPException(status_code=404, detail="User not found.")
    return await handle_calendar_chat(
        user_id=body.user_id,
        query=body.message.strip(),
        tz_name=body.timezone,
        settings=c.settings,
        mcp_client=c.mcp_client,
        calendar_id=body.calendar_id,
    )


class CreateEventBody(BaseModel):
    user_id: str
    summary: str = Field(min_length=1, max_length=200)
    start_time: str
    end_time: str
    timezone: str = "Asia/Kolkata"
    location: str = ""
    description: str = ""
    reminder_minutes: int = Field(default=30, ge=0, le=40320)
    calendar_id: str = "primary"
    human_confirmed: bool = False


class UpdateEventBody(BaseModel):
    user_id: str
    calendar_id: str = "primary"
    summary: str | None = None
    start_time: str | None = None
    end_time: str | None = None
    timezone: str = "Asia/Kolkata"
    location: str | None = None
    description: str | None = None
    human_confirmed: bool = False


class DeleteEventBody(BaseModel):
    user_id: str
    calendar_id: str = "primary"
    human_confirmed: bool = False


def _c(request: Request) -> AppContainer:
    return request.app.state.container


@router.get("/calendar/calendars")
async def list_calendars(
    request: Request,
    user_id: str = Query(...),
) -> dict:
    c = _c(request)
    try:
        return await c.mcp_client.call_tool(
            user_id=user_id,
            tool_name="list_calendars",
            arguments={},
            mode="live",
        )
    except MCPClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/calendar/events")
async def list_events(
    request: Request,
    user_id: str = Query(...),
    days: int = Query(default=30, ge=1, le=90),
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    timezone: str = Query(default="Asia/Kolkata"),
    calendar_id: str = Query(default="primary"),
) -> dict:
    c = _c(request)
    if start_date and end_date:
        s_date, e_date = start_date, end_date
    else:
        s_date, e_date = date_range_for_timezone(tz_name=timezone, days_ahead=days, anchor=start_date)

    t_min, t_max = to_rfc3339_bounds(s_date, e_date, tz_name=timezone)
    try:
        resp = await c.mcp_client.call_tool(
            user_id=user_id,
            tool_name="list_events",
            arguments={
                "calendarId": calendar_id,
                "startTime": t_min,
                "endTime": t_max,
                "timeZone": timezone,
                "orderBy": "startTime",
            },
            mode="live",
        )
        raw_events = resp.get("events", [])
        safe_events: list[dict[str, Any]] = []
        for ev in raw_events:
            safe_events.append(
                {
                    "id": ev.get("id") or ev.get("eventId") or "",
                    "summary": sanitize_calendar_text(ev.get("summary") or "(No title)", max_len=140),
                    "start_time": ev.get("startTime") or ev.get("start", {}).get("dateTime") or ev.get("start", {}).get("date") or "",
                    "end_time": ev.get("endTime") or ev.get("end", {}).get("dateTime") or ev.get("end", {}).get("date") or "",
                    "location": sanitize_calendar_text(ev.get("location") or "", max_len=160),
                    "availability": ev.get("availability", "BUSY"),
                    "html_link": ev.get("htmlLink") or "",
                }
            )
        return {
            "user_id": user_id,
            "calendar_id": calendar_id,
            "timezone": timezone,
            "start_date": s_date.isoformat(),
            "end_date": e_date.isoformat(),
            "count": len(safe_events),
            "events": safe_events,
        }
    except MCPClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/calendar/availability")
async def get_availability(
    request: Request,
    user_id: str = Query(...),
    days: int = Query(default=30, ge=1, le=90),
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    timezone: str = Query(default="Asia/Kolkata"),
    min_consecutive_days: int = Query(default=3, ge=1, le=14),
    calendar_id: str = Query(default="primary"),
) -> dict:
    c = _c(request)
    if start_date and end_date:
        s_date, e_date = start_date, end_date
    else:
        s_date, e_date = date_range_for_timezone(tz_name=timezone, days_ahead=days, anchor=start_date)

    t_min, t_max = to_rfc3339_bounds(s_date, e_date, tz_name=timezone)
    try:
        resp = await c.mcp_client.call_tool(
            user_id=user_id,
            tool_name="list_events",
            arguments={
                "calendarId": calendar_id,
                "startTime": t_min,
                "endTime": t_max,
                "timeZone": timezone,
                "orderBy": "startTime",
            },
            mode="live",
        )
        summary = compute_availability(
            user_id=user_id,
            mode="live",
            events=resp.get("events", []),
            start_date=s_date,
            end_date=e_date,
            tz_name=timezone,
            min_consecutive_days=min_consecutive_days,
            data_complete=True,
        )
    except Exception as exc:
        summary = compute_availability(
            user_id=user_id,
            mode="live",
            events=None,
            start_date=s_date,
            end_date=e_date,
            tz_name=timezone,
            min_consecutive_days=min_consecutive_days,
            data_complete=False,
            error_message=str(exc),
        )
    return summary.model_dump(mode="json")


@router.post("/calendar/events")
async def create_event(body: CreateEventBody, request: Request) -> dict:
    c = _c(request)
    if not body.human_confirmed:
        raise HTTPException(
            status_code=403,
            detail="Explicit human confirmation is required before creating a calendar event.",
        )

    description = body.description.strip()
    if body.location.strip():
        maps_url = f"https://www.google.com/maps/search/?api=1&query={quote_plus(body.location.strip())}"
        if maps_url not in description:
            description = f"{description}\n\nGoogle Maps: {maps_url}".strip()

    def _strip_offset(iso_str: str) -> str:
        # Google Calendar MCP v1 schema expects local ISO time without UTC offset when `timeZone` is set
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            from zoneinfo import ZoneInfo

            dt = dt.astimezone(ZoneInfo(body.timezone))
        return dt.replace(tzinfo=None).isoformat(timespec="seconds")

    args: dict[str, Any] = {
        "calendarId": body.calendar_id,
        "summary": body.summary.strip(),
        "startTime": _strip_offset(body.start_time),
        "endTime": _strip_offset(body.end_time),
        "timeZone": body.timezone,
        "useDefaultReminders": False,
        "overrideReminders": [{"method": "popup", "minutes": body.reminder_minutes}],
    }
    if body.location.strip():
        args["location"] = body.location.strip()
    if description:
        args["description"] = description
    try:
        created_resp = await c.mcp_client.call_tool(
            user_id=body.user_id,
            tool_name="create_event",
            arguments=args,
            mode="live",
            human_confirmed=True,
        )
        created_ev = created_resp.get("event", created_resp)
        google_event_id = str(created_ev.get("id") or created_ev.get("eventId") or "")
        if not google_event_id:
            raise MCPClientError("Calendar MCP create_event returned no event ID.")

        # Separate verification read via `get_event`
        verified_resp = await c.mcp_client.call_tool(
            user_id=body.user_id,
            tool_name="get_event",
            arguments={"calendarId": body.calendar_id, "eventId": google_event_id},
            mode="live",
        )
        verified_ev = verified_resp.get("event", verified_resp)
        return {
            "verified": True,
            "verified_at": datetime.now(timezone.utc).isoformat(),
            "google_event_id": google_event_id,
            "summary": verified_ev.get("summary") or body.summary,
            "html_link": verified_ev.get("htmlLink") or created_ev.get("htmlLink") or "",
            "start_time": verified_ev.get("startTime") or body.start_time,
            "end_time": verified_ev.get("endTime") or body.end_time,
        }
    except HumanApprovalRequiredError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except MCPClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.patch("/calendar/events/{google_event_id}")
async def update_event(
    google_event_id: str, body: UpdateEventBody, request: Request
) -> dict:
    c = _c(request)
    if not body.human_confirmed:
        raise HTTPException(
            status_code=403,
            detail="Explicit human confirmation is required before updating a calendar event.",
        )

    args: dict[str, Any] = {
        "eventId": google_event_id,
        "calendarId": body.calendar_id,
        "timeZone": body.timezone,
    }
    if body.summary is not None:
        args["summary"] = body.summary
    if body.start_time is not None:
        args["startTime"] = body.start_time
    if body.end_time is not None:
        args["endTime"] = body.end_time
    if body.location is not None:
        args["location"] = body.location
    if body.description is not None:
        args["description"] = body.description

    try:
        await c.mcp_client.call_tool(
            user_id=body.user_id,
            tool_name="update_event",
            arguments=args,
            mode="live",
            human_confirmed=True,
        )
        verified_resp = await c.mcp_client.call_tool(
            user_id=body.user_id,
            tool_name="get_event",
            arguments={"calendarId": body.calendar_id, "eventId": google_event_id},
            mode="live",
        )
        ev = verified_resp.get("event", verified_resp)
        return {
            "verified": True,
            "google_event_id": google_event_id,
            "summary": ev.get("summary") or "",
            "start_time": ev.get("startTime") or "",
            "end_time": ev.get("endTime") or "",
            "html_link": ev.get("htmlLink") or "",
        }
    except MCPClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.delete("/calendar/events/{google_event_id}")
async def delete_event(
    google_event_id: str, body: DeleteEventBody, request: Request
) -> dict:
    c = _c(request)
    if not body.human_confirmed:
        raise HTTPException(
            status_code=403,
            detail="Explicit human confirmation is required before deleting a calendar event.",
        )
    try:
        return await c.mcp_client.call_tool(
            user_id=body.user_id,
            tool_name="delete_event",
            arguments={
                "eventId": google_event_id,
                "calendarId": body.calendar_id,
                "notificationLevel": "NONE",
            },
            mode="live",
            human_confirmed=True,
        )
    except MCPClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/calendar/tools")
async def discover_mcp_tools(
    request: Request,
    user_id: str = Query(...),
) -> dict:
    c = _c(request)
    try:
        tools = await c.mcp_client.discover_tools(user_id=user_id, mode="live")
        return {
            "endpoint": c.settings.google_calendar_mcp_url,
            "tools": tools,
        }
    except MCPClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/calendar/logs")
def get_tool_logs(
    request: Request,
    user_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[dict]:
    return _c(request).repo.list_tool_logs(user_id=user_id, limit=limit)


@router.get("/calendar/usage")
def get_api_usage(
    request: Request,
    user_id: str | None = Query(default=None),
) -> dict:
    c = _c(request)
    return c.repo.get_api_usage_stats(
        user_id=user_id,
        daily_quota_limit=c.settings.mcp_daily_quota_limit,
        mode="live",
    )
