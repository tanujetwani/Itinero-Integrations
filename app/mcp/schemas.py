"""Verified tool schemas for the official Google Calendar MCP server.

Endpoint: https://calendarmcp.googleapis.com/mcp/v1
Reference: https://developers.google.com/workspace/calendar/api/v3/reference/mcp
Only documented tools and parameters are defined here.
"""

from __future__ import annotations

from typing import Any

OFFICIAL_CALENDAR_MCP_URL = "https://calendarmcp.googleapis.com/mcp/v1"

SUPPORTED_TOOLS: dict[str, dict[str, Any]] = {
    "list_calendars": {
        "name": "list_calendars",
        "description": "Returns a list of calendars the user owns or has subscribed to.",
        "api_units": 1,
        "requires_human_confirmation": False,
        "inputSchema": {
            "type": "object",
            "properties": {
                "pageSize": {"type": "integer", "description": "Max calendars per page (default 100, max 250)."},
                "pageToken": {"type": "string", "description": "Pagination token."},
            },
            "required": [],
        },
    },
    "list_events": {
        "name": "list_events",
        "description": "Returns events on a given calendar matching specified constraints.",
        "api_units": 1,
        "requires_human_confirmation": False,
        "inputSchema": {
            "type": "object",
            "properties": {
                "calendarId": {"type": "string", "description": "Calendar ID or email; defaults to primary."},
                "eventType": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Event types: DEFAULT, OUT_OF_OFFICE, FOCUS_TIME, FROM_GMAIL.",
                },
                "startTime": {"type": "string", "description": "Lower bound (ISO 8601)."},
                "endTime": {"type": "string", "description": "Upper bound (ISO 8601)."},
                "timeZone": {"type": "string", "description": "IANA timezone ID (e.g. Asia/Kolkata)."},
                "pageSize": {"type": "integer", "description": "Max events per page."},
                "pageToken": {"type": "string", "description": "Pagination token."},
                "orderBy": {"type": "string", "description": "startTime or updated."},
                "fullText": {"type": "string", "description": "Optional text filter."},
            },
            "required": [],
        },
    },
    "suggest_time": {
        "name": "suggest_time",
        "description": "Suggests available time periods across one or multiple attendee calendars.",
        "api_units": 2,
        "requires_human_confirmation": False,
        "inputSchema": {
            "type": "object",
            "properties": {
                "attendeeEmails": {"type": "array", "items": {"type": "string"}},
                "startTime": {"type": "string"},
                "endTime": {"type": "string"},
                "durationMinutes": {"type": "integer"},
                "timeZone": {"type": "string"},
                "preferences": {"type": "object"},
            },
            "required": ["attendeeEmails", "startTime", "endTime", "durationMinutes"],
        },
    },
    "create_event": {
        "name": "create_event",
        "description": "Creates a new event on a designated Google Calendar.",
        "api_units": 1,
        "requires_human_confirmation": True,
        "inputSchema": {
            "type": "object",
            "properties": {
                "calendarId": {"type": "string"},
                "summary": {"type": "string"},
                "description": {"type": "string"},
                "location": {"type": "string"},
                "startTime": {"type": "string"},
                "endTime": {"type": "string"},
                "timeZone": {"type": "string"},
                "allDay": {"type": "boolean"},
                "attendeeEmails": {"type": "array", "items": {"type": "string"}},
                "reminders": {"type": "object"},
                "colorId": {"type": "string"},
                "visibility": {"type": "string"},
            },
            "required": ["summary", "startTime", "endTime"],
        },
    },
    "get_event": {
        "name": "get_event",
        "description": "Retrieves details of a single calendar event.",
        "api_units": 1,
        "requires_human_confirmation": False,
        "inputSchema": {
            "type": "object",
            "properties": {
                "eventId": {"type": "string"},
                "calendarId": {"type": "string"},
            },
            "required": ["eventId"],
        },
    },
    "update_event": {
        "name": "update_event",
        "description": "Updates an existing event on a specified calendar.",
        "api_units": 1,
        "requires_human_confirmation": True,
        "inputSchema": {
            "type": "object",
            "properties": {
                "eventId": {"type": "string"},
                "calendarId": {"type": "string"},
                "summary": {"type": "string"},
                "description": {"type": "string"},
                "location": {"type": "string"},
                "startTime": {"type": "string"},
                "endTime": {"type": "string"},
                "timeZone": {"type": "string"},
                "allDay": {"type": "boolean"},
                "notificationLevel": {"type": "string", "enum": ["NONE", "EXTERNAL_ONLY", "ALL"]},
                "availability": {"type": "string", "enum": ["FREE", "BUSY"]},
            },
            "required": ["eventId"],
        },
    },
    "delete_event": {
        "name": "delete_event",
        "description": "Deletes an event from a designated calendar.",
        "api_units": 1,
        "requires_human_confirmation": True,
        "inputSchema": {
            "type": "object",
            "properties": {
                "eventId": {"type": "string"},
                "calendarId": {"type": "string"},
                "notificationLevel": {"type": "string", "enum": ["NONE", "EXTERNAL_ONLY", "ALL"]},
            },
            "required": ["eventId"],
        },
    },
}


def get_allowed_tool_names() -> list[str]:
    return list(SUPPORTED_TOOLS.keys())
