"""Google Calendar MCP Assistant — Clean, Focused, LIVE-Only Tool.

Run:
    streamlit run frontend/streamlit_app.py --server.port 8501
"""

from __future__ import annotations

import html
import os
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pandas as pd
import streamlit as st

DEFAULT_API_BASE_URL = os.getenv("API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
FALLBACK_API_URLS = [DEFAULT_API_BASE_URL, "http://localhost:8000", "http://127.0.0.1:8001"]


@st.cache_data(ttl=60)
def _detect_api_base_url() -> str:
    seen: set[str] = set()
    for url in FALLBACK_API_URLS:
        clean = url.rstrip("/")
        if clean in seen:
            continue
        seen.add(clean)
        try:
            with httpx.Client(timeout=2.0) as client:
                r = client.get(f"{clean}/health")
            if r.status_code == 200 and r.json().get("service") == "vero-calendar-mcp-poc":
                return clean
        except Exception:
            continue
    return DEFAULT_API_BASE_URL


st.set_page_config(
    page_title="Google Calendar MCP Tool",
    page_icon="📅",
    layout="wide",
    initial_sidebar_state="expanded",
)

API_BASE_URL = _detect_api_base_url()

st.markdown(
    """
    <style>
    .hero-box {
        background: linear-gradient(120deg, #0f172a 0%, #1d4ed8 60%, #0284c7 100%);
        color: #ffffff;
        padding: 1.1rem 1.5rem;
        border-radius: 12px;
        margin-bottom: 1rem;
    }
    .hero-box h1 { margin: 0; font-size: 1.6rem; font-weight: 700; }
    .hero-box p { margin: 0.25rem 0 0; opacity: 0.9; font-size: 0.92rem; }
    .pill-ok {
        display: inline-block; background: #dcfce7; color: #166534;
        padding: 0.2rem 0.65rem; border-radius: 999px; font-weight: 600; font-size: 0.78rem;
    }
    .pill-off {
        display: inline-block; background: #fee2e2; color: #991b1b;
        padding: 0.2rem 0.65rem; border-radius: 999px; font-weight: 600; font-size: 0.78rem;
    }
    .cal-grid {
        display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 6px; margin-top: 0.5rem;
    }
    .cal-cell {
        border-radius: 8px; padding: 0.45rem 0.4rem; font-size: 0.78rem;
        border: 1px solid rgba(15, 23, 42, 0.08); text-align: center;
    }
    .cal-free { background: #dcfce7; color: #14532d; }
    .cal-busy { background: #fee2e2; color: #7f1d1d; }
    .cal-unknown { background: #e5e7eb; color: #374151; }
    </style>
    """,
    unsafe_allow_html=True,
)


def api_call(method: str, path: str, params: dict[str, Any] | None = None, json_body: dict[str, Any] | None = None) -> tuple[bool, Any]:
    try:
        with httpx.Client(timeout=25.0) as client:
            r = client.request(method, f"{API_BASE_URL}{path}", params=params, json=json_body)
        if r.status_code >= 400:
            detail = r.json().get("detail", r.text) if "application/json" in r.headers.get("content-type", "") else r.text
            return False, detail
        return True, r.json()
    except Exception as exc:
        return False, f"Cannot reach FastAPI backend at {API_BASE_URL}: {exc}"


# ---------------------------------------------------------------------------
# Backend health & OAuth callback banner
# ---------------------------------------------------------------------------
ok_health, health_data = api_call("GET", "/health")
if not ok_health or health_data.get("service") != "vero-calendar-mcp-poc":
    st.error(f"FastAPI backend not found at `{API_BASE_URL}`.")
    st.info("Start FastAPI: `uvicorn app.api.main:app --port 8000`")
    st.stop()

cfg_info = health_data.get("config", {})

qp = st.query_params
oauth_event = qp.get("oauth")
if oauth_event == "connected":
    st.toast("Google Calendar connected!", icon="✅")
    st.query_params.clear()
elif oauth_event == "denied":
    st.error("Google Calendar permission was denied.")
    st.query_params.clear()
elif oauth_event == "error":
    st.error(f"Google OAuth error: {qp.get('reason', 'unknown error')}")
    st.query_params.clear()

ok_users, users = api_call("GET", "/users")
if not ok_users:
    st.error(f"Could not load users: {users}")
    st.stop()

# ---------------------------------------------------------------------------
# Sidebar: Account, Google OAuth Connection & Quota Counter
# ---------------------------------------------------------------------------
with st.sidebar:
    st.markdown("### 📅 Calendar MCP Tool")
    st.caption("Live Google Calendar via OAuth 2.0")
    st.divider()

    with st.expander("➕ Add / Switch Account", expanded=(len(users) == 0)):
        with st.form("register_form", clear_on_submit=True):
            new_name = st.text_input("Full Name", placeholder="Your Name")
            new_email = st.text_input("Google Email", placeholder="you@gmail.com")
            new_tz = st.selectbox(
                "Time Zone",
                ["Asia/Kolkata", "UTC", "Europe/London", "America/New_York", "Asia/Singapore"],
                index=0,
            )
            if st.form_submit_button("Save Profile", type="primary", use_container_width=True):
                if not new_name.strip() or "@" not in new_email or "." not in new_email.split("@")[-1]:
                    st.error("Please enter a valid name and email (e.g. name@gmail.com).")
                else:
                    ok_cu, cu = api_call(
                        "POST",
                        "/users",
                        json_body={"display_name": new_name.strip(), "email": new_email.strip().lower(), "timezone": new_tz},
                    )
                    if ok_cu:
                        st.toast(f"Saved {cu['display_name']}!")
                        st.rerun()
                    else:
                        st.error(cu)

    if not users:
        st.info("Add your profile above to connect Google Calendar.")
        st.stop()

    user_options = {f"{u['display_name']} ({u['email']})": u for u in users}
    selected_label = st.selectbox("Active Account", list(user_options.keys()))
    active_user = user_options[selected_label]
    user_id = active_user["id"]

    if st.session_state.get("_active_user_id") != user_id:
        st.session_state["_active_user_id"] = user_id
        st.session_state["cal_chat_history"] = []
        st.session_state["pending_chat_action"] = None

    tz_choice = st.selectbox(
        "Display Time Zone",
        ["Asia/Kolkata", "UTC", "Europe/London", "America/New_York", "Asia/Singapore"],
        index=0,
    )

    st.divider()
    st.markdown("#### 🔗 Google Calendar Connection")
    ok_st, conn_status = api_call("GET", "/auth/status", params={"user_id": user_id})
    is_connected = ok_st and conn_status.get("connected")
    status_label = conn_status.get("status", "disconnected") if ok_st else "error"

    if is_connected:
        st.success("Connected (LIVE)")
        st.caption(f"Account: `{conn_status.get('calendar_email') or 'primary'}`")
        if conn_status.get("token_expires_at"):
            st.caption(f"Expires: `{conn_status['token_expires_at'][:19]}Z`")
        if st.button("Disconnect & Revoke", use_container_width=True):
            ok_d, _ = api_call("POST", "/auth/disconnect", params={"user_id": user_id})
            if ok_d:
                st.toast("Disconnected and revoked.")
                st.rerun()
    else:
        st.warning(f"Status: {status_label}")
        if isinstance(conn_status, dict) and conn_status.get("last_error"):
            st.caption(f"Error: {conn_status['last_error']}")
        if cfg_info.get("oauth_configured"):
            if st.button("Connect Google Calendar", type="primary", use_container_width=True):
                ok_o, odata = api_call("GET", "/auth/google/start", params={"user_id": user_id})
                if ok_o:
                    st.link_button("👉 Authorize in Google", url=odata["authorization_url"], type="primary", use_container_width=True)
                    st.caption("After consent, Google redirects right back here.")
                else:
                    st.error(odata)
        else:
            st.error("Set `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` in `.env`.")

    st.divider()
    st.markdown("#### 📊 API Usage (Today)")
    ok_u, usage = api_call("GET", "/calendar/usage", params={"user_id": user_id})
    if ok_u:
        c1, c2 = st.columns(2)
        c1.metric("Calls", usage["total_calls"])
        c2.metric("Units", usage["total_api_units"])
        st.caption(f"Est. remaining: **{usage['quota_remaining_estimate']}** / {usage['quota_limit_daily']}")

# ---------------------------------------------------------------------------
# Header
# ---------------------------------------------------------------------------
pill = (
    '<span class="pill-ok">CONNECTED · LIVE</span>'
    if is_connected
    else '<span class="pill-off">NOT CONNECTED</span>'
)
st.markdown(
    (
        '<div class="hero-box">'
        '<div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">'
        '<div><h1>Google Calendar Assistant</h1>'
        '<p>Check availability, find free dates, create reminders &amp; manage events via official Calendar MCP</p></div>'
        f'<div>{pill}</div>'
        '</div></div>'
    ),
    unsafe_allow_html=True,
)

if not is_connected:
    st.info(
        "Connect your Google Calendar in the left sidebar to inspect your real availability and manage events. "
        "While disconnected, dates are shown **GREY (unknown)** — never assumed free."
    )

tab_chat, tab_avail, tab_events, tab_logs = st.tabs(
    ["💬 Calendar Chat", "📅 Availability & Free Dates", "🗓️ Events & Reminders", "🧾 MCP Logs & Tools"]
)

# ---------------------------------------------------------------------------
# Tab 1: Natural-Language Google Calendar Chat
# ---------------------------------------------------------------------------
with tab_chat:
    st.caption(
        "Try: *\"What's on my calendar this week?\"* · *\"Am I free next weekend?\"* · "
        "*\"Add a reminder tomorrow at 10am to call hotel\"* · *\"Cancel my meeting Design Sync\"*"
    )
    if "cal_chat_history" not in st.session_state:
        st.session_state["cal_chat_history"] = []
    if "pending_chat_action" not in st.session_state:
        st.session_state["pending_chat_action"] = None

    for msg in st.session_state["cal_chat_history"]:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])

    # Show explicit human confirmation card if the assistant proposed a write/delete action
    pending = st.session_state.get("pending_chat_action")
    if pending:
        with st.container(border=True):
            if pending["type"] == "create_event":
                st.markdown(f"**Approval required — Create event:** `{pending['summary']}`")
                st.caption(f"{pending['start_time']} → {pending['end_time']}")
                chosen_reminder = st.number_input(
                    "Reminder (minutes before event)",
                    min_value=0,
                    max_value=10080,
                    value=int(pending.get("reminder_minutes", 30)),
                    step=1,
                    key="chat_pending_reminder_min",
                )
                ca, cb = st.columns(2)
                if ca.button("✅ Confirm & Add to Google Calendar", type="primary", use_container_width=True, disabled=not is_connected):
                    ok_cr, cr = api_call(
                        "POST",
                        "/calendar/events",
                        json_body={
                            "user_id": user_id,
                            "summary": pending["summary"],
                            "start_time": pending["start_time"],
                            "end_time": pending["end_time"],
                            "timezone": pending.get("timezone", tz_choice),
                            "location": pending.get("location", ""),
                            "reminder_minutes": int(chosen_reminder),
                            "human_confirmed": True,
                        },
                    )
                    if ok_cr:
                        st.session_state["cal_chat_history"].append(
                            {"role": "assistant", "content": f"✅ Created & verified! Event ID: `{cr['google_event_id']}`" + (f" · [Open in Google Calendar]({cr['html_link']})" if cr.get("html_link") else "")}
                        )
                        st.session_state["pending_chat_action"] = None
                        st.rerun()
                    else:
                        st.error(cr)
                if cb.button("Cancel", use_container_width=True):
                    st.session_state["pending_chat_action"] = None
                    st.rerun()
            elif pending["type"] == "update_event":
                st.markdown(f"**Approval required — Update event:** `{pending['current_summary']}`")
                st.caption(f"Proposed: `{pending['summary']}` · `{pending['start_time']}` → `{pending['end_time']}`")
                ua, ub = st.columns(2)
                if ua.button("✅ Confirm & Update Event", type="primary", use_container_width=True, disabled=not is_connected):
                    ok_up, up = api_call(
                        "PATCH",
                        f"/calendar/events/{pending['google_event_id']}",
                        json_body={
                            "user_id": user_id,
                            "summary": pending["summary"],
                            "start_time": pending["start_time"],
                            "end_time": pending["end_time"],
                            "timezone": pending.get("timezone", tz_choice),
                            "location": pending.get("location"),
                            "human_confirmed": True,
                        },
                    )
                    if ok_up:
                        st.session_state["cal_chat_history"].append(
                            {"role": "assistant", "content": f"✅ Updated & verified! Event ID: `{pending['google_event_id']}`"}
                        )
                        st.session_state["pending_chat_action"] = None
                        st.rerun()
                    else:
                        st.error(up)
                if ub.button("Keep Unchanged", use_container_width=True):
                    st.session_state["pending_chat_action"] = None
                    st.rerun()
            elif pending["type"] == "delete_event":
                st.markdown(f"**Approval required — Delete event:** `{pending['summary']}`")
                st.caption(f"When: `{pending['start_time']}` · ID: `{pending['google_event_id']}`")
                da, db = st.columns(2)
                if da.button("🗑️ Confirm & Delete Event", type="primary", use_container_width=True, disabled=not is_connected):
                    ok_dl, dl = api_call(
                        "DELETE",
                        f"/calendar/events/{pending['google_event_id']}",
                        json_body={"user_id": user_id, "human_confirmed": True},
                    )
                    if ok_dl:
                        st.session_state["cal_chat_history"].append(
                            {"role": "assistant", "content": f"🗑️ Deleted `{pending['summary']}` from your Google Calendar."}
                        )
                        st.session_state["pending_chat_action"] = None
                        st.rerun()
                    else:
                        st.error(dl)
                if db.button("Keep Event", use_container_width=True):
                    st.session_state["pending_chat_action"] = None
                    st.rerun()

    user_prompt = st.chat_input("Ask anything about your Google Calendar...")
    if user_prompt:
        st.session_state["cal_chat_history"].append({"role": "user", "content": user_prompt})
        with st.spinner("Checking your Google Calendar..."):
            ok_ch, ch = api_call(
                "POST",
                "/calendar/chat",
                json_body={"user_id": user_id, "message": user_prompt, "timezone": tz_choice},
            )
        if ok_ch:
            parser_tag = ch.get("parser", "")
            tool_cat = ch.get("tool_category") or ch.get("action", "").upper()
            badge_parts = [p for p in (f"Category: `{tool_cat}`" if tool_cat else "", f"Agent: `{parser_tag}`" if parser_tag else "") if p]
            badge = f"\n\n<sub>{' · '.join(badge_parts)}</sub>" if badge_parts else ""
            st.session_state["cal_chat_history"].append({"role": "assistant", "content": ch["reply"] + badge})
            st.session_state["pending_chat_action"] = ch.get("pending_action")
        else:
            st.session_state["cal_chat_history"].append({"role": "assistant", "content": f"❌ Error: {ch}"})
            st.session_state["pending_chat_action"] = None
        st.rerun()

# ---------------------------------------------------------------------------
# Tab 1: Availability & Free Dates
# ---------------------------------------------------------------------------
with tab_avail:
    c1, c2, c3 = st.columns([2, 1, 1])
    days_ahead = c1.slider("Days ahead", 7, 60, 30)
    min_consec = c2.slider("Min free streak (days)", 1, 7, 3)
    custom_range = c3.checkbox("Custom dates")

    params: dict[str, Any] = {
        "user_id": user_id,
        "timezone": tz_choice,
        "min_consecutive_days": min_consec,
    }
    if custom_range:
        d1, d2 = st.columns(2)
        params["start_date"] = d1.date_input("Start", value=date.today()).isoformat()
        params["end_date"] = d2.date_input("End", value=date.today() + timedelta(days=29)).isoformat()
    else:
        params["days"] = days_ahead

    if not is_connected:
        st.caption("Connect your Google Calendar in the sidebar to view live availability.")
        ok_av, av = False, None
    else:
        ok_av, av = api_call("GET", "/calendar/availability", params=params)
    if ok_av and av:
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Free Days", sum(1 for d in av["days"] if d["status"] == "free"))
        m2.metric("Busy Days", sum(1 for d in av["days"] if d["status"] == "busy"))
        m3.metric("Unknown Days", sum(1 for d in av["days"] if d["status"] == "unknown"))
        m4.metric("Conflicts", av["conflicts_detected"])

        if not av["data_complete"]:
            st.warning(f"Availability incomplete: {av.get('error_message')}")

        cells = []
        for d in av["days"]:
            dt = date.fromisoformat(d["date"])
            css = {"free": "cal-free", "busy": "cal-busy"}.get(d["status"], "cal-unknown")
            note = html.escape(str(d.get("note", "")), quote=True)
            cells.append(
                f'<div class="cal-cell {css}" title="{note}">'
                f'<strong>{dt.strftime("%d %b")}</strong><br/>'
                f'<span style="opacity:0.8">{html.escape(str(d["weekday"]))}</span><br/>'
                f'<span>{d["status"].upper()}</span></div>'
            )
        st.markdown(f'<div class="cal-grid">{"".join(cells)}</div>', unsafe_allow_html=True)
        st.caption("🟩 Free  |  🟥 Busy  |  ⬜ Unknown (not connected or failed — never treated as free)")

        col_w, col_c = st.columns(2)
        with col_w:
            st.markdown("#### Free Weekends")
            if av["free_weekends"]:
                for w in av["free_weekends"]:
                    st.write(f"• {w['label']}")
            else:
                st.caption("No free weekends in this range.")
        with col_c:
            st.markdown(f"#### Consecutive Free Windows (≥ {min_consec}d)")
            if av["consecutive_free_windows"]:
                st.dataframe(pd.DataFrame(av["consecutive_free_windows"]), use_container_width=True)
            else:
                st.caption("No consecutive free windows found.")
    elif is_connected:
        st.error(av)

# ---------------------------------------------------------------------------
# Tab 2: Events & Reminders (Create / View / Reschedule / Delete)
# ---------------------------------------------------------------------------
with tab_events:
    st.markdown("### ➕ Create Event or Reminder")
    with st.form("create_event_form"):
        ev_title = st.text_input("Title", placeholder="e.g. Flight Check-in Reminder / Hotel Check-in / Meeting")
        fc1, fc2, fc3 = st.columns(3)
        ev_date = fc1.date_input("Date", value=date.today() + timedelta(days=1))
        ev_start = fc2.time_input("Start time", value=time(9, 0))
        ev_end = fc3.time_input("End time", value=time(10, 0))

        fc4, fc5 = st.columns([2, 1])
        ev_location = fc4.text_input("Location (optional — adds Google Maps link)", placeholder="e.g. Nagpur Airport")
        ev_reminder = fc5.number_input("Reminder (minutes before)", min_value=0, max_value=10080, value=60, step=15)
        ev_desc = st.text_area("Notes / Booking ref (optional)", height=70, placeholder="PNR, confirmation ID, or agenda...")
        ev_confirm = st.checkbox("I confirm adding this event to my live Google Calendar.")
        submit_create = st.form_submit_button("Add Event & Verify", type="primary", use_container_width=True)

    if submit_create:
        if not is_connected:
            st.error("Connect your Google Calendar first.")
        elif not ev_confirm:
            st.error("Please check the confirmation box before creating an event.")
        elif not ev_title.strip():
            st.error("Event title is required.")
        else:
            tz = ZoneInfo(tz_choice)
            s_dt = datetime.combine(ev_date, ev_start, tzinfo=tz)
            e_dt = datetime.combine(ev_date, ev_end, tzinfo=tz)
            if e_dt <= s_dt:
                e_dt = s_dt + timedelta(hours=1)
            ok_cr, cr = api_call(
                "POST",
                "/calendar/events",
                json_body={
                    "user_id": user_id,
                    "summary": ev_title.strip(),
                    "start_time": s_dt.isoformat(),
                    "end_time": e_dt.isoformat(),
                    "timezone": tz_choice,
                    "location": ev_location.strip(),
                    "description": ev_desc.strip(),
                    "reminder_minutes": int(ev_reminder),
                    "human_confirmed": True,
                },
            )
            if ok_cr:
                st.success(f"Created & verified via get_event! ID: `{cr['google_event_id']}`")
                if cr.get("html_link"):
                    st.markdown(f"[Open in Google Calendar]({cr['html_link']})")
            else:
                st.error(cr)

    st.divider()
    st.markdown("### 🗓️ Upcoming Events (Next 30 Days)")
    if not is_connected:
        st.caption("Connect your Google Calendar to view and manage events.")
    else:
        ok_ev, ev_data = api_call("GET", "/calendar/events", params={"user_id": user_id, "days": 30, "timezone": tz_choice})
        if ok_ev:
            events = ev_data.get("events", [])
            st.caption(f"{len(events)} event(s) found ({ev_data['start_date']} → {ev_data['end_date']}, {tz_choice})")
            for ev in events:
                eid = ev["id"]
                with st.expander(f"{ev['start_time'][:16].replace('T', ' ')} · {ev['summary']}"):
                    st.write(f"**ID:** `{eid}`  |  **Location:** {ev.get('location') or '—'}  |  **Status:** `{ev.get('availability', 'BUSY')}`")
                    if ev.get("html_link"):
                        st.markdown(f"[Open in Google Calendar]({ev['html_link']})")
                    b1, b2 = st.columns(2)
                    with b1:
                        if st.button("🕒 Move +1 hr", key=f"mv_{eid}"):
                            try:
                                ns = (datetime.fromisoformat(ev["start_time"].replace("Z", "+00:00")) + timedelta(hours=1)).isoformat()
                                ne = (datetime.fromisoformat(ev["end_time"].replace("Z", "+00:00")) + timedelta(hours=1)).isoformat()
                                ok_up, up = api_call(
                                    "PATCH",
                                    f"/calendar/events/{eid}",
                                    json_body={"user_id": user_id, "start_time": ns, "end_time": ne, "timezone": tz_choice, "human_confirmed": True},
                                )
                                if ok_up:
                                    st.toast("Event moved +1 hr & verified!")
                                    st.rerun()
                                else:
                                    st.error(up)
                            except Exception as exc:
                                st.error(f"Could not reschedule: {exc}")
                    with b2:
                        if st.button("🗑️ Delete Event", key=f"del_{eid}"):
                            ok_dl, dl = api_call(
                                "DELETE",
                                f"/calendar/events/{eid}",
                                json_body={"user_id": user_id, "human_confirmed": True},
                            )
                            if ok_dl:
                                st.toast("Event deleted from Google Calendar.")
                                st.rerun()
                            else:
                                st.error(dl)
        else:
            st.error(ev_data)

# ---------------------------------------------------------------------------
# Tab 3: MCP Tool Logs & Schemas
# ---------------------------------------------------------------------------
with tab_logs:
    st.markdown("### 🧾 Redacted MCP Execution Logs")
    ok_l, logs = api_call("GET", "/calendar/logs", params={"user_id": user_id, "limit": 50})
    if ok_l and logs:
        df = pd.DataFrame(logs)[
            ["created_at", "tool_name", "response_status", "latency_ms", "http_status", "api_units", "request_summary", "error_message"]
        ]
        st.dataframe(df, use_container_width=True)
    else:
        st.caption("No logs yet.")

    st.markdown("### 🔧 Google Calendar MCP Tool Schemas")
    if is_connected:
        ok_t, tools_resp = api_call("GET", "/calendar/tools", params={"user_id": user_id})
        if ok_t:
            st.caption(f"Endpoint: `{tools_resp['endpoint']}`")
            for t in tools_resp["tools"]:
                with st.expander(f"`{t['name']}` — {t['description']}"):
                    st.json(t.get("inputSchema", {}))
        else:
            st.warning(f"Could not discover live MCP tools: {tools_resp}")
    else:
        st.caption("Connect your Google Calendar to inspect live MCP tool schemas.")
