# Itinero.company — Vero AI × Google Calendar MCP (POC)

A standalone, working Proof of Concept (POC) integrating **Google Calendar** (via the official **Google Calendar MCP Server**) with **Vero**, the AI travel assistant of **Itinero.company**.

Users can connect their Google Calendar, discover available travel dates (including free weekends & consecutive windows), receive personalized trip recommendations with itemized budgets, generate day-wise itineraries, explicitly approve writes, and sync/verify events on Google Calendar — plus run privacy-preserving **group travel availability** checks.

---

## Architecture Diagram

```mermaid
flowchart LR
    U[User / Traveler] --> UI[Streamlit Travel Dashboard]
    UI --> API[FastAPI Backend]
    API --> LG[LangGraph Orchestrator]

    subgraph Agents [Vero AI Orchestration]
        LG --> PI[Intent Parser\nGemini / Deterministic]
        PI --> CA[Calendar Agent]
        CA --> RA[Recommendation Agent\n+ Budget Engine]
        RA --> IA[Itinerary Agent]
        IA --> HA[Human Approval Gate]
    end

    CA --> MCPC[CalendarMCPClient\nRetry + Redaction + Logging]
    HA -->|Explicit Confirm| SYNC[CalendarSyncService\nIdempotent + Verify via get_event]
    SYNC --> MCPC

    MCPC -->|DEMO Mode| MOCK[MockCalendarMCPServer]
    MCPC -->|LIVE Mode| GMCP[Google Calendar MCP Server\ncalendarmcp.googleapis.com/mcp/v1]
    GMCP --> GCAL[Google Calendar]

    API --> DB[(SQLite POC Store\nEncrypted Tokens + 7 Tables)]
    MCPC --> DB
```

## LangGraph Workflow Diagram

```mermaid
flowchart TD
    S([START]) --> N1[parse_intent\nExtract source, budget, duration, prefs]
    N1 --> N2[check_calendar\nMCP list_events → Deterministic Availability]
    N2 --> N3[recommend_destinations\nTop 3 destinations + Budget Engine]
    N3 --> N4[build_itinerary\nDay-wise draft + Maps links + Idempotency keys]
    N4 --> N5[await_approval\nHuman-in-the-loop Gate]
    N5 --> E([END — Wait for User Confirmation])
    E -.->|POST /vero/approve\nhuman_confirmed=true| SY[CalendarSyncService\ncreate_event → separate get_event verify]
```

---

## Project Structure

```text
├── app/
│   ├── config.py                    # Pydantic Settings (.env loader, never leaks secrets)
│   ├── db/
│   │   ├── database.py              # SQLite schema (7 required tables + oauth_states)
│   │   ├── models.py                # Pydantic request/response/domain models
│   │   └── repository.py            # User-isolated CRUD layer
│   ├── security/
│   │   ├── crypto.py                # Fernet encryption for OAuth tokens at rest
│   │   ├── oauth.py                 # Google OAuth 2.0 + PKCE + state replay protection + revoke
│   │   └── sanitizer.py             # Prompt-injection sanitizer & log redactor
│   ├── mcp/
│   │   ├── schemas.py               # Verified Google Calendar MCP v1 tool schemas
│   │   ├── mock_server.py           # Stateful DEMO mode MCP server
│   │   └── client.py                # Official MCP SDK streamable HTTP client (v1 & v2 compat)
│   ├── services/
│   │   ├── availability.py          # Deterministic availability engine (failed = UNKNOWN)
│   │   ├── travel_catalog.py        # Sample destination catalog (clearly labeled MOCK)
│   │   ├── budget_engine.py         # Deterministic itemized budget calculator
│   │   ├── itinerary.py             # Day-wise itinerary + Google Maps links + idempotency
│   │   ├── group_availability.py    # Privacy-preserving group common-date calculator
│   │   └── calendar_sync.py         # Human-approved sync, duplicate prevention, get_event verify
│   ├── agents/
│   │   ├── llm.py                   # Optional Gemini LLM intent parser + deterministic fallback
│   │   ├── state.py                 # LangGraph TypedDict state
│   │   └── graph.py                 # Compiled LangGraph StateGraph
│   └── api/
│       ├── container.py             # Dependency wiring & demo user seeding
│       ├── main.py                  # FastAPI entrypoint
│       └── routes/                  # auth.py, calendar.py, vero.py, group.py
├── frontend/
│   └── streamlit_app.py             # Itinero.company × Vero AI responsive dashboard
├── tests/                           # 16+ automated pytest tests covering every requirement
├── scripts/
│   └── demo_smoke_test.py           # CLI end-to-end smoke test
├── requirements.txt                 # Compatible pinned versions
├── .env.example                     # Safe configuration template
└── README.md
```

---

## Database Schema (SQLite)

| Table | Purpose |
| :--- | :--- |
| `users` | Traveler profiles (`id`, `email`, `display_name`, `timezone`). |
| `calendar_connections` | Connection status, scopes, encrypted access/refresh tokens (Fernet), expiry, last error. |
| `trips` | Planned trips, budget breakdown, recommendations, `data_source_label` (`SAMPLE_MOCK_DATA`). |
| `trip_members` | Group travel memberships with explicit `consent_granted` flag. |
| `itinerary_events` | Day-wise travel events with `idempotency_key`, Maps URL, reminder minutes, cost. |
| `calendar_event_mapping` | Links `itinerary_events` → `google_event_id`, `html_link`, `sync_status`, `verified_at`. |
| `tool_execution_logs` | Redacted MCP call audit log (no tokens, no private meeting descriptions), latency, status, `api_units`. |
| `oauth_states` | One-time CSRF / PKCE state storage to prevent OAuth state forgery & replay attacks. |

---

## API Documentation

Interactive OpenAPI docs are automatically served at `http://localhost:8000/docs`.

| Method & Path | Description |
| :--- | :--- |
| `GET /health` | Service health & safe non-sensitive configuration status. |
| `GET /users`, `POST /users` | List or register traveler profiles. |
| `GET /auth/status?user_id=...` | Current Google Calendar connection status. |
| `POST /auth/demo/connect?user_id=...` | Connect simulated DEMO calendar. |
| `GET /auth/google/start?user_id=...` | Start real Google OAuth 2.0 flow with PKCE & CSRF state. |
| `GET /auth/google/callback` | Validate state, exchange code, encrypt & persist tokens. |
| `POST /auth/disconnect?user_id=...` | Revoke Google token (best-effort) and wipe local encrypted tokens. |
| `GET /calendar/availability` | Next 30 days (or custom range) free/busy/unknown summary + weekends + consecutive windows. |
| `GET /calendar/tools` | Discover supported MCP tool schemas (live `tools/list` or verified catalog). |
| `PATCH /calendar/events/{event_id}` | Reschedule event (requires `human_confirmed=true`). |
| `DELETE /calendar/events/{event_id}` | Cancel & delete app-created event (requires `human_confirmed=true`). |
| `GET /calendar/logs` | Redacted MCP tool execution audit log. |
| `GET /calendar/usage` | Daily MCP call count, API units used & quota remaining estimate. |
| `POST /vero/plan` | Run full LangGraph orchestrator (stops at human approval gate). |
| `POST /vero/approve` | Execute approved sync (`create_event` + separate `get_event` verification + idempotency). |
| `GET /vero/trips`, `GET /vero/trips/{trip_id}` | User-isolated trip & itinerary lookup. |
| `POST /group/trips` | Create a group trip. |
| `POST /group/{trip_id}/members` | Add consenting member to group trip. |
| `GET /group/{trip_id}/availability` | Privacy-preserving common free dates across consenting members. |

---

## Quick Start (Windows PowerShell)

```powershell
# 1. Create and activate a virtual environment (optional if using Anaconda)
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Install pinned dependencies
pip install -r requirements.txt

# 3. Copy .env.example to .env if you don't already have one
if (-not (Test-Path .env)) { Copy-Item .env.example .env }

# 4. Run automated tests
pytest -v

# 5. Run CLI end-to-end smoke test (DEMO mode)
python -m scripts.demo_smoke_test

# 6. Terminal 1 — Start FastAPI backend
uvicorn app.api.main:app --reload --port 8000

# 7. Terminal 2 — Start Streamlit travel dashboard
streamlit run frontend/streamlit_app.py --server.port 8501
```

Open:
- **Streamlit UI:** http://localhost:8501
- **FastAPI Docs:** http://localhost:8000/docs

---

## Step-by-Step Google Cloud Configuration (LIVE Mode)

Reference docs:
- [Configure the Google Calendar MCP Server](https://developers.google.com/workspace/calendar/api/guides/configure-mcp-server)
- [Google Calendar MCP Reference](https://developers.google.com/workspace/calendar/api/v3/reference/mcp)
- [Google Calendar API Quotas](https://developers.google.com/workspace/calendar/api/guides/quotas)

1. **Create or select a Google Cloud Project** in the [Google Cloud Console](https://console.cloud.google.com/).
2. **Enable Google Calendar API:**
   - Go to **APIs & Services → Library**.
   - Search for **Google Calendar API** and click **Enable**.
3. **Enable the Google Calendar MCP API (`calendarmcp.googleapis.com`):**
   - In **APIs & Services → Library** (or via `gcloud`), enable the **Calendar MCP API**:
     ```powershell
     gcloud services enable calendar-json.googleapis.com calendarmcp.googleapis.com
     ```
4. **Configure the OAuth Consent Screen:**
   - Go to **Google Auth Platform → Branding / Audience**.
   - Choose **External** (or Internal for Workspace org), fill app name (`Itinero Vero AI POC`), support email, and add your own email as a **Test User**.
   - Add **minimum required scopes**:
     - `https://www.googleapis.com/auth/calendar.readonly`
     - `https://www.googleapis.com/auth/calendar.events`
5. **Create an OAuth 2.0 Client Marked for AI-Powered Agents:**
   - Go to **Google Auth Platform → Clients → Create Client**.
   - Select application type **Web application**.
   - Enable the checkbox / designation for **AI-powered agents** (as required by Google Workspace MCP governance).
   - Add Authorized Redirect URI:
     ```
     http://localhost:8000/auth/google/callback
     ```
   - Copy the **Client ID** and **Client Secret**.
6. **Generate an encryption key for persisted OAuth tokens:**
   ```powershell
   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```
7. **Update `.env`:**
   ```env
   APP_MODE=live
   APP_SECRET_KEY=<generated-fernet-key>
   GOOGLE_CLIENT_ID=<your-client-id>
   GOOGLE_CLIENT_SECRET=<your-client-secret>
   GOOGLE_REDIRECT_URI=http://localhost:8000/auth/google/callback
   GOOGLE_CALENDAR_MCP_URL=https://calendarmcp.googleapis.com/mcp/v1
   ```
8. **Restart FastAPI & Streamlit**, switch Mode to **LIVE**, click **Connect Google Calendar (Live OAuth)**, and complete consent in the browser.

> **Security Note:** Never commit `.env`. All tokens are Fernet-encrypted at rest in SQLite and are never passed to Gemini/LLMs or written to logs.

---

## Supported Google Calendar MCP Tools

Endpoint: `https://calendarmcp.googleapis.com/mcp/v1`

| Tool | Purpose | Human Confirmation | Est. API Units |
| :--- | :--- | :---: | :---: |
| `list_calendars` | Resolve calendar IDs owned/subscribed by user | No | 1 |
| `list_events` | Fetch events inside a time window | No | 1 |
| `suggest_time` | Compute free slots across attendee calendars | No | 2 |
| `create_event` | Create a travel event on the calendar | **Yes** | 1 |
| `get_event` | Separate read-back verification after create/update | No | 1 |
| `update_event` | Reschedule an app-created travel event | **Yes** | 1 |
| `delete_event` | Cancel & delete an app-created travel event | **Yes** | 1 |

---

## Estimated API Usage & Cost Calculation

Per Google Workspace Calendar MCP documentation (Standard Tier):
- **Standard Free Quota:** **5,000 requests/day per project per product** (check current limits in Cloud Console Quotas).
- **Typical single-user trip planning flow:**
  - `list_events` (30-day check): **1 call**
  - Create 8 itinerary events (`create_event` × 8): **8 calls**
  - Separate verification (`get_event` × 8): **8 calls**
  - Optional reschedule/cancel: **2 calls**
  - **Total per planned & synced trip ≈ 19 MCP calls**
- **Capacity on Standard Free Tier:** ~**260 complete trips/day** at **₹0 / \$0** Calendar MCP cost.
- **Group Travel (3 members):** `list_events` × 3 = **3 calls** per group availability check.
- **LLM Cost (Gemini 2.0 Flash, optional):** Intent extraction uses ~150 input + ~80 output tokens per query (well under free-tier limits or pennies per thousand queries). When offline or unconfigured, Vero automatically uses the deterministic parser at zero cost.

---

## Five-Minute POC Demonstration Script

1. **0:00 – 0:45 | Context & Branding:** Open http://localhost:8501. Highlight **DEMO MODE** badge (simulated data clearly labeled), active traveler **Aarav Kulkarni**, and **Asia/Kolkata** timezone.
2. **0:45 – 1:30 | Calendar Availability Grid:** Switch to **📅 Availability Calendar**. Point out **Green (Free)**, **Red (Busy)**, free weekends, and consecutive 3-day windows. Temporarily select scenario `mcp_error` in the sidebar to prove **failed responses turn Grey (Unknown), NEVER Green (Free)**. Switch back to `default`.
3. **1:30 – 2:45 | Vero AI Planning (LangGraph):** On **💬 Vero AI Travel Planner**, submit the default Nagpur prompt (*"3-day trip from Nagpur under ₹10,000 next month whenever I am free"*). Show the LangGraph trace (`parse_intent → check_calendar → recommend_destinations → build_itinerary → await_approval`), 3 destination cards with **SAMPLE/MOCK** pricing badges, itemized budget chart, and day-wise itinerary with Google Maps links.
4. **2:45 – 3:45 | Human Approval, Sync & Duplicate Prevention:** Show that **Add to Google Calendar** is disabled until the user checks explicit confirmation. Check it, click sync, show the **simulated verification label** and event IDs. Click **Add to Google Calendar** a second time to prove **0 duplicates created** (idempotency). Test **+1 hr Reschedule** and **Cancel Event** on one activity.
5. **3:45 – 4:30 | Privacy-Preserving Group Travel:** Switch to **👥 Group Availability**, click **Create / Refresh Demo Group Trip (Aarav, Rohan, Ananya)**. Show common available dates (e.g., `3/3 free`) and emphasize that Rohan's and Ananya's private meeting titles/descriptions are never exposed.
6. **4:30 – 5:00 | Observability & Live Readiness:** Switch to **🧾 MCP Tool Logs & Schemas**. Point out redacted `request_summary`, `create_event` + separate `get_event` verification calls, latency, **API Usage Counter**, and the verified `calendarmcp.googleapis.com/mcp/v1` tool schemas ready for **LIVE Mode**.
