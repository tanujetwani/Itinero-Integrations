"""Official Google Calendar MCP Client (LIVE ONLY).

Connects exclusively to Google's official Streamable HTTP MCP server:
  https://calendarmcp.googleapis.com/mcp/v1

Features:
- Supports both MCP Python SDK 2.x (`streamable_http_client`) and 1.x (`streamablehttp_client`).
- Discovers live tool schemas via `session.list_tools()`.
- Validates tool calls against the verified Google Calendar MCP allowlist.
- Requires explicit `human_confirmed=True` for write tools (`create_event`, `update_event`, `delete_event`).
- Exponential backoff retries on transient HTTP 429 / 503 / timeout errors.
- Logs every tool execution to `tool_execution_logs` with redacted payloads (no tokens, no private descriptions).
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import httpx

from app.config import Settings
from app.db.repository import Repository
from app.mcp.schemas import SUPPORTED_TOOLS
from app.security.oauth import GoogleOAuthService, OAuthError
from app.security.sanitizer import redact_for_logging


class MCPClientError(RuntimeError):
    """Structured error raised by CalendarMCPClient."""

    def __init__(self, message: str, status_code: int = 500, code: str = "error"):
        super().__init__(message)
        self.status_code = status_code
        self.code = code


class HumanApprovalRequiredError(MCPClientError):
    """Raised when a mutating MCP tool is invoked without explicit human approval."""

    def __init__(self, tool_name: str):
        super().__init__(
            f"Human confirmation is required before executing '{tool_name}'.",
            status_code=403,
            code="human_confirmation_required",
        )


class CalendarMCPClient:
    """Client for the official Google Calendar MCP server (LIVE only)."""

    def __init__(
        self,
        settings: Settings,
        repo: Repository,
        oauth_service: GoogleOAuthService,
    ):
        self.settings = settings
        self.repo = repo
        self.oauth = oauth_service

    async def discover_tools(self, user_id: str, mode: str | None = None) -> list[dict[str, Any]]:
        """Discover actual tool schemas from Google's live MCP endpoint."""
        access_token = self.oauth.get_valid_access_token(user_id)
        t0 = time.perf_counter()
        try:
            tools = await self._live_list_tools(access_token)
            latency = (time.perf_counter() - t0) * 1000
            self.repo.log_tool_execution(
                user_id=user_id,
                trip_id=None,
                mode="live",
                tool_name="tools/list",
                endpoint=self.settings.google_calendar_mcp_url,
                request_summary="{}",
                response_status="success",
                latency_ms=latency,
                http_status=200,
                api_units=1,
            )
            return tools
        except Exception as exc:
            latency = (time.perf_counter() - t0) * 1000
            self.repo.log_tool_execution(
                user_id=user_id,
                trip_id=None,
                mode="live",
                tool_name="tools/list",
                endpoint=self.settings.google_calendar_mcp_url,
                request_summary="{}",
                response_status="error",
                latency_ms=latency,
                http_status=None,
                api_units=1,
                error_message=str(exc)[:300],
            )
            raise MCPClientError(f"Failed to discover live MCP tools: {exc}") from exc

    async def call_tool(
        self,
        *,
        user_id: str,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        trip_id: str | None = None,
        mode: str | None = None,
        human_confirmed: bool = False,
    ) -> dict[str, Any]:
        """Execute a supported Google Calendar MCP tool with guardrails, retries, and logging."""
        if tool_name not in SUPPORTED_TOOLS:
            raise MCPClientError(
                f"Tool '{tool_name}' is not in the verified Google Calendar MCP allowlist.",
                status_code=400,
                code="unsupported_tool",
            )

        spec = SUPPORTED_TOOLS[tool_name]
        if spec.get("requires_human_confirmation") and not human_confirmed:
            raise HumanApprovalRequiredError(tool_name)

        args = dict(arguments or {})
        redacted_summary = json.dumps(redact_for_logging(args), ensure_ascii=False)[:500]
        endpoint = self.settings.google_calendar_mcp_url
        api_units = int(spec.get("api_units", 1))
        max_retries = max(1, int(self.settings.mcp_max_retries))

        last_err: Exception | None = None
        for attempt in range(max_retries):
            t0 = time.perf_counter()
            try:
                access_token = self.oauth.get_valid_access_token(user_id)
                result = await self._live_call_tool(access_token, tool_name, args)

                latency = (time.perf_counter() - t0) * 1000
                self.repo.log_tool_execution(
                    user_id=user_id,
                    trip_id=trip_id,
                    mode="live",
                    tool_name=tool_name,
                    endpoint=endpoint,
                    request_summary=redacted_summary,
                    response_status="success",
                    latency_ms=latency,
                    http_status=200,
                    api_units=api_units,
                )
                return result

            except OAuthError as exc:
                latency = (time.perf_counter() - t0) * 1000
                self.repo.log_tool_execution(
                    user_id=user_id,
                    trip_id=trip_id,
                    mode="live",
                    tool_name=tool_name,
                    endpoint=endpoint,
                    request_summary=redacted_summary,
                    response_status="permission_denied",
                    latency_ms=latency,
                    http_status=401,
                    api_units=0,
                    error_message=str(exc)[:300],
                )
                raise MCPClientError(str(exc), status_code=401, code="oauth_error") from exc

            except Exception as exc:
                # Unwrap Python 3.11+ / anyio ExceptionGroup so real MCP errors are visible
                root_exc = exc
                if hasattr(exc, "exceptions") and getattr(exc, "exceptions"):
                    sub = exc.exceptions[0]
                    root_exc = sub.exceptions[0] if (hasattr(sub, "exceptions") and getattr(sub, "exceptions")) else sub
                err_text = str(root_exc)
                latency = (time.perf_counter() - t0) * 1000
                status_code = getattr(getattr(root_exc, "response", None), "status_code", None)
                is_timeout = isinstance(root_exc, (httpx.TimeoutException, asyncio.TimeoutError))
                log_status = (
                    "rate_limited"
                    if status_code == 429
                    else "timeout"
                    if is_timeout
                    else "error"
                )
                self.repo.log_tool_execution(
                    user_id=user_id,
                    trip_id=trip_id,
                    mode="live",
                    tool_name=tool_name,
                    endpoint=endpoint,
                    request_summary=redacted_summary,
                    response_status=log_status,
                    latency_ms=latency,
                    http_status=status_code,
                    api_units=api_units,
                    error_message=err_text[:300],
                )
                last_err = MCPClientError(
                    f"Calendar MCP '{tool_name}' failed: {err_text}",
                    status_code=status_code or 502,
                    code=log_status,
                )
                if (status_code in (429, 503) or is_timeout) and attempt + 1 < max_retries:
                    await asyncio.sleep(0.2 * (2**attempt))
                    continue
                raise last_err from exc

        raise last_err or MCPClientError(f"Calendar MCP '{tool_name}' failed.")

    async def _live_list_tools(self, access_token: str) -> list[dict[str, Any]]:
        from mcp import ClientSession

        url = self.settings.google_calendar_mcp_url
        headers = {"Authorization": f"Bearer {access_token}"}
        async with _open_streamable_http(url, headers, self.settings.mcp_request_timeout_seconds) as (
            read_stream,
            write_stream,
        ):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                response = await session.list_tools()
                return [
                    {
                        "name": t.name,
                        "description": t.description or "",
                        "inputSchema": getattr(t, "inputSchema", None) or getattr(t, "input_schema", {}),
                    }
                    for t in response.tools
                ]

    async def _live_call_tool(
        self, access_token: str, tool_name: str, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        from mcp import ClientSession

        url = self.settings.google_calendar_mcp_url
        headers = {"Authorization": f"Bearer {access_token}"}
        async with _open_streamable_http(url, headers, self.settings.mcp_request_timeout_seconds) as (
            read_stream,
            write_stream,
        ):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                result = await session.call_tool(tool_name, arguments)
                return _normalize_mcp_tool_result(result)


class _open_streamable_http:
    """Compatibility async context manager supporting MCP Python SDK v2.x and v1.x."""

    def __init__(self, url: str, headers: dict[str, str], timeout: float):
        self.url = url
        self.headers = headers
        self.timeout = timeout
        self._cm: Any = None
        self._http_client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> tuple[Any, Any]:
        try:
            from mcp.client.streamable_http import streamable_http_client

            self._http_client = httpx.AsyncClient(headers=self.headers, timeout=self.timeout)
            self._cm = streamable_http_client(self.url, http_client=self._http_client)
        except ImportError:
            from mcp.client.streamable_http import streamablehttp_client  # type: ignore[attr-defined]

            self._cm = streamablehttp_client(
                self.url, headers=self.headers, timeout=self.timeout
            )
        streams = await self._cm.__aenter__()
        return streams[0], streams[1]

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._cm is not None:
            await self._cm.__aexit__(exc_type, exc, tb)
        if self._http_client is not None:
            await self._http_client.aclose()


def _normalize_mcp_tool_result(result: Any) -> dict[str, Any]:
    """Extract structured JSON or text content from an MCP CallToolResult."""
    if getattr(result, "isError", False) or getattr(result, "is_error", False):
        msg = "MCP server returned an error result."
        content = getattr(result, "content", None) or []
        if content and hasattr(content[0], "text"):
            msg = content[0].text
        raise MCPClientError(msg, status_code=500, code="mcp_tool_error")

    structured = getattr(result, "structuredContent", None) or getattr(
        result, "structured_content", None
    )
    if isinstance(structured, dict):
        return structured

    content = getattr(result, "content", None) or []
    for item in content:
        text = getattr(item, "text", None)
        if text:
            try:
                parsed = json.loads(text)
                if isinstance(parsed, dict):
                    return parsed
                return {"result": parsed}
            except json.JSONDecodeError:
                return {"text": text}
    return {"raw": str(result)}
