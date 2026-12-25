"""Pydantic models for Vero AI × Google Calendar MCP POC."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


ExecutionMode = Literal["demo", "live"]
DayStatus = Literal["free", "busy", "partial", "unknown"]


class UserCreate(BaseModel):
    email: str
    display_name: str
    timezone: str = "Asia/Kolkata"


class UserResponse(BaseModel):
    id: str
    email: str
    display_name: str
    timezone: str
    created_at: str


class CalendarConnectionStatus(BaseModel):
    user_id: str
    connected: bool
    mode: ExecutionMode
    status: Literal["connected", "disconnected", "expired", "permission_denied", "error"]
    calendar_email: str | None = None
    primary_calendar_id: str = "primary"
    scopes: list[str] = Field(default_factory=list)
    token_expires_at: str | None = None
    last_checked_at: str | None = None
    last_error: str | None = None


class DayAvailability(BaseModel):
    date: date
    weekday: str
    is_weekend: bool
    status: DayStatus
    conflict_count: int = 0
    busy_windows: list[dict[str, str]] = Field(default_factory=list)
    note: str = ""


class AvailabilitySummary(BaseModel):
    user_id: str
    mode: ExecutionMode
    timezone: str
    start_date: date
    end_date: date
    data_complete: bool
    error_message: str | None = None
    days: list[DayAvailability] = Field(default_factory=list)
    free_weekends: list[dict[str, Any]] = Field(default_factory=list)
    consecutive_free_windows: list[dict[str, Any]] = Field(default_factory=list)
    conflicts_detected: int = 0


class TravelIntent(BaseModel):
    raw_query: str
    source_city: str = "Nagpur"
    budget_inr: float = 10000.0
    duration_days: int = 3
    month_hint: str | None = None
    preferences: list[str] = Field(default_factory=list)
    timezone: str = "Asia/Kolkata"
    group_size: int = 1


class BudgetBreakdown(BaseModel):
    transport_inr: float
    accommodation_inr: float
    food_inr: float
    local_commute_inr: float
    activities_inr: float
    contingency_inr: float
    total_inr: float
    within_budget: bool
    budget_inr: float
    remaining_inr: float
    pricing_label: str = "SAMPLE / ESTIMATED (MOCK DATA)"


class DestinationRecommendation(BaseModel):
    destination: str
    state: str
    distance_km_from_source: int
    travel_mode: str
    tagline: str
    highlights: list[str]
    best_for: list[str]
    recommended_window: dict[str, Any] | None = None
    budget: BudgetBreakdown
    pricing_label: str = "SAMPLE / ESTIMATED (MOCK DATA)"


class ItineraryEventDraft(BaseModel):
    day_number: int
    event_type: Literal[
        "departure",
        "arrival",
        "hotel_checkin",
        "hotel_checkout",
        "sightseeing",
        "meal",
        "other",
    ]
    title: str
    description: str
    location: str
    maps_url: str
    start_time: str
    end_time: str
    timezone: str = "Asia/Kolkata"
    reminder_minutes: int = 60
    estimated_cost_inr: float = 0.0
    idempotency_key: str


class PlanRequest(BaseModel):
    user_id: str
    query: str
    mode: ExecutionMode | None = None
    start_date: date | None = None
    end_date: date | None = None
    timezone: str = "Asia/Kolkata"
    selected_destination: str | None = None


class ApproveSyncRequest(BaseModel):
    user_id: str
    trip_id: str
    human_confirmed: bool = False
    mode: ExecutionMode | None = None
    selected_event_ids: list[str] | None = None


class RescheduleEventRequest(BaseModel):
    user_id: str
    new_start_time: str
    new_end_time: str
    new_title: str | None = None
    new_location: str | None = None
    human_confirmed: bool = False
    mode: ExecutionMode | None = None


class CancelEventRequest(BaseModel):
    user_id: str
    human_confirmed: bool = False
    mode: ExecutionMode | None = None


class GroupTripCreateRequest(BaseModel):
    owner_user_id: str
    title: str
    source_city: str = "Nagpur"
    budget_inr: float = 10000.0
    duration_days: int = 3
    timezone: str = "Asia/Kolkata"
    mode: ExecutionMode = "live"


class GroupMemberAddRequest(BaseModel):
    user_id: str
    consent_granted: bool = False


class GroupAvailabilityDay(BaseModel):
    date: date
    weekday: str
    available_count: int
    total_members: int
    unknown_count: int
    busy_count: int
    status: Literal["all_free", "partial_free", "none_free", "unknown"]
    available_member_names: list[str] = Field(default_factory=list)


class GroupAvailabilityResponse(BaseModel):
    trip_id: str
    timezone: str
    duration_days: int
    total_members: int
    consenting_members: int
    days: list[GroupAvailabilityDay] = Field(default_factory=list)
    recommended_windows: list[dict[str, Any]] = Field(default_factory=list)
    privacy_note: str = (
        "Private event titles, descriptions, attendees, and locations are never shared across members."
    )


class ToolLogEntry(BaseModel):
    id: str
    user_id: str | None
    trip_id: str | None
    mode: ExecutionMode
    tool_name: str
    endpoint: str
    request_summary: str
    response_status: str
    latency_ms: float
    http_status: int | None
    api_units: int
    error_message: str | None
    created_at: str


class ApiUsageStats(BaseModel):
    total_calls: int
    total_api_units: int
    quota_limit_daily: int
    quota_remaining_estimate: int
    success_calls: int
    error_calls: int
    rate_limited_calls: int
    by_tool: dict[str, int]
    mode: str
