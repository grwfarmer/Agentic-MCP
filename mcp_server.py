"""
mcp_server.py - exposes the fake CRM as an MCP server.

What MCP gives us
-----------------
MCP (Model Context Protocol) is a standard way to offer "tools" to any AI
agent. Each tool has a name, a description and a typed input schema. An agent
(LangGraph, Claude Desktop, ADK, Copilot...) connects, asks "what tools do you
have?", and the model decides which to call. We write the integration ONCE
and any MCP-capable agent can use it.

Architect's view: this is the same job an API facade / EAI layer does in a
Siebel estate, but the consumer is an AI model, so the tool DESCRIPTIONS
matter: they are what the model reads to decide what to do.

Transport
---------
"Streamable HTTP": the server runs as its own service on
http://127.0.0.1:8000/mcp, separate from the agent, as it would in production.

Stage 3 adds
------------
  * API-key authentication (ApiKeyMiddleware): no valid key, no access.
    Each key belongs to a named client, so we know WHO called.
  * Tool annotations: each tool declares if it is read-only. The agent uses
    this to decide which calls need human approval.
  * Audit logging: every tool call is logged as JSON (client, tool, args,
    duration, outcome). See log_setup.py.

Run it:   python mcp_server.py
"""

import hmac
import logging
import os
import time

import uvicorn
from dotenv import load_dotenv
from mcp.server.fastmcp import Context, FastMCP
from mcp.types import ToolAnnotations

import crm_data
from log_setup import get_logger, log_event

load_dotenv()
log = get_logger("mcp_server")

HOST, PORT = "127.0.0.1", 8000

# Tool annotations are part of the MCP standard. They are hints the server
# gives to clients about what a tool does.
READ_ONLY = ToolAnnotations(readOnlyHint=True)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False)

mcp = FastMCP(
    "siebel-style-crm",
    instructions=(
        "Tools for a Siebel-style CRM: look up accounts and contacts, read "
        "service requests (SRs), create SRs and update SR status. "
        "Always look a record up before changing it."
    ),
)


# ---------------------------------------------------------------------------
# Authentication: API keys
# ---------------------------------------------------------------------------

def load_api_keys() -> dict[str, str]:
    """Read MCP_API_KEYS from .env, in the form  client-name:key,client-name:key
    Returns {key: client-name}."""
    raw = os.getenv("MCP_API_KEYS", "")
    keys = {}
    for pair in filter(None, (p.strip() for p in raw.split(","))):
        client, _, key = pair.partition(":")
        keys[key.strip()] = client.strip()
    return keys


class ApiKeyMiddleware:
    """Checks every HTTP request for a valid 'X-API-Key' header BEFORE it
    reaches MCP. A missing or wrong key gets HTTP 401 and is logged.

    This is "ASGI middleware": a wrapper around the web app. It is written
    out by hand (rather than using a helper class) because MCP responses can
    stream, and a plain ASGI wrapper never interferes with streaming."""

    def __init__(self, app, api_keys: dict[str, str]):
        self.app = app
        self.api_keys = api_keys

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        headers = {k.decode().lower(): v.decode() for k, v in scope["headers"]}
        supplied = headers.get("x-api-key", "")
        client = None
        for key, name in self.api_keys.items():
            # compare_digest takes the same time whether the key is nearly
            # right or totally wrong, so an attacker can't guess it bit by bit.
            if hmac.compare_digest(supplied.encode(), key.encode()):
                client = name

        if client is None:
            log_event(log, "auth_rejected", level=30,
                      reason="missing key" if not supplied else "invalid key",
                      remote=scope.get("client", ("?",))[0], path=scope["path"])
            await send({"type": "http.response.start", "status": 401,
                        "headers": [(b"content-type", b"application/json")]})
            await send({"type": "http.response.body",
                        "body": b'{"error": "invalid or missing API key"}'})
            return

        # Remember who the caller is, so tools can log it.
        scope.setdefault("state", {})["client"] = client
        await self.app(scope, receive, send)


# ---------------------------------------------------------------------------
# Audit logging: every tool goes through run_tool()
# ---------------------------------------------------------------------------

def run_tool(ctx: Context, tool: str, func, **args):
    """Call a CRM function, timing it and writing one audit log line with
    who called, what they asked for and how it went."""
    request = ctx.request_context.request          # the HTTP request behind this call
    client = request.state.client                   # set by ApiKeyMiddleware
    agent_session = request.headers.get("x-agent-session", "-")  # correlation id from the agent
    started = time.perf_counter()
    try:
        result = func(**args)
        outcome = "ok" if result is not None else "not_found"
        return result
    except Exception as exc:
        outcome = f"error: {exc}"
        raise
    finally:
        log_event(log, "tool_call", client=client, agent_session=agent_session,
                  tool=tool, args=args, outcome=outcome,
                  duration_ms=round((time.perf_counter() - started) * 1000, 1))


def must_exist(value, message: str):
    if value is None:
        raise ValueError(message)
    return value


# ---------------------------------------------------------------------------
# Read tools. Safe: they change nothing.
# The docstring of each function becomes the tool description the model sees,
# and the type hints become its input schema. The 'ctx' parameter is filled
# in by FastMCP and is hidden from the model.
# ---------------------------------------------------------------------------

@mcp.tool(annotations=READ_ONLY)
def search_accounts(name_contains: str, ctx: Context) -> list[dict]:
    """Find CRM accounts whose name contains the given text (case-insensitive).
    Returns each account's row_id, name, location, type, status and industry."""
    return run_tool(ctx, "search_accounts", crm_data.search_accounts,
                    name_contains=name_contains)


@mcp.tool(annotations=READ_ONLY)
def get_account(account_id: str, ctx: Context) -> dict:
    """Get one account by its row_id (e.g. '1-7XK2P'), including its contacts.
    The primary contact is listed first."""
    account = run_tool(ctx, "get_account", crm_data.get_account, account_id=account_id)
    return must_exist(account, f"No account with row_id {account_id}")


@mcp.tool(annotations=READ_ONLY)
def list_service_requests(account_id: str, ctx: Context, status: str | None = None) -> list[dict]:
    """List service requests (SRs) for an account, newest first.
    Optionally filter by status: Open, In Progress, Pending Customer, Closed."""
    return run_tool(ctx, "list_service_requests", crm_data.list_service_requests,
                    account_id=account_id, status=status)


@mcp.tool(annotations=READ_ONLY)
def get_service_request(sr_number: str, ctx: Context) -> dict:
    """Get one service request by its SR number (e.g. '1-1000523')."""
    sr = run_tool(ctx, "get_service_request", crm_data.get_service_request, sr_number=sr_number)
    return must_exist(sr, f"No service request {sr_number}")


@mcp.tool(annotations=READ_ONLY)
def get_picklists() -> dict:
    """Return the allowed values for SR area, sub-area, severity and status.
    Call this before creating or updating an SR so you use valid values."""
    return {
        "areas": crm_data.SR_AREAS,
        "severities": crm_data.SR_SEVERITIES,
        "statuses": crm_data.SR_STATUSES,
    }


# ---------------------------------------------------------------------------
# Write tools. These change data, so they are annotated readOnlyHint=False
# and the agent must get a human's approval before calling them.
# ---------------------------------------------------------------------------

@mcp.tool(annotations=WRITE)
def create_service_request(account_id: str, contact_id: str, area: str, sub_area: str,
                           severity: str, abstract: str, description: str,
                           ctx: Context) -> dict:
    """WRITE: create a new service request on an account. The contact must
    belong to that account. area/sub_area/severity must be picklist values
    (see get_picklists). abstract is a one-line summary. New SRs start Open."""
    return run_tool(ctx, "create_service_request", crm_data.create_service_request,
                    account_id=account_id, contact_id=contact_id, area=area,
                    sub_area=sub_area, severity=severity, abstract=abstract,
                    description=description)


@mcp.tool(annotations=WRITE)
def update_service_request_status(sr_number: str, new_status: str, comment: str,
                                  ctx: Context) -> dict:
    """WRITE: change the status of a service request and record why.
    new_status must be one of: Open, In Progress, Pending Customer, Closed."""
    return run_tool(ctx, "update_service_request_status",
                    crm_data.update_service_request_status,
                    sr_number=sr_number, new_status=new_status, comment=comment)


if __name__ == "__main__":
    api_keys = load_api_keys()
    if not api_keys:
        # Fail closed: refuse to run an unprotected server.
        raise SystemExit("No API keys set. Add MCP_API_KEYS to your .env (see .env.example).")

    crm_data.init_db()  # create + seed crm.db on first run
    logging.getLogger("mcp").setLevel(logging.WARNING)  # hide the SDK's own chatter
    app = ApiKeyMiddleware(mcp.streamable_http_app(), api_keys)
    log_event(log, "server_start", url=f"http://{HOST}:{PORT}/mcp", clients=sorted(api_keys.values()))
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")
