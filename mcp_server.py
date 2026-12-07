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
We use "streamable HTTP" rather than stdio, so the server runs as a separate
service on http://127.0.0.1:8000/mcp. That mirrors a real deployment (agent and
CRM integration in different processes/hosts) and lets us add API-key auth in
Stage 3.

Run it:   python mcp_server.py
"""

from mcp.server.fastmcp import FastMCP

import crm_data

mcp = FastMCP(
    "siebel-style-crm",
    instructions=(
        "Tools for a Siebel-style CRM: look up accounts and contacts, read "
        "service requests (SRs), create SRs and update SR status. "
        "Always look a record up before changing it."
    ),
    host="127.0.0.1",
    port=8000,
)


# ---------------------------------------------------------------------------
# Read tools. Safe: they change nothing.
# The docstring of each function becomes the tool description the model sees,
# and the type hints become its input schema.
# ---------------------------------------------------------------------------

@mcp.tool()
def search_accounts(name_contains: str) -> list[dict]:
    """Find CRM accounts whose name contains the given text (case-insensitive).
    Returns each account's row_id, name, location, type, status and industry."""
    return crm_data.search_accounts(name_contains)


@mcp.tool()
def get_account(account_id: str) -> dict:
    """Get one account by its row_id (e.g. '1-7XK2P'), including its contacts.
    The primary contact is listed first."""
    account = crm_data.get_account(account_id)
    if account is None:
        raise ValueError(f"No account with row_id {account_id}")
    return account


@mcp.tool()
def list_service_requests(account_id: str, status: str | None = None) -> list[dict]:
    """List service requests (SRs) for an account, newest first.
    Optionally filter by status: Open, In Progress, Pending Customer, Closed."""
    return crm_data.list_service_requests(account_id, status)


@mcp.tool()
def get_service_request(sr_number: str) -> dict:
    """Get one service request by its SR number (e.g. '1-1000523')."""
    sr = crm_data.get_service_request(sr_number)
    if sr is None:
        raise ValueError(f"No service request {sr_number}")
    return sr


@mcp.tool()
def get_picklists() -> dict:
    """Return the allowed values for SR area, sub-area, severity and status.
    Call this before creating or updating an SR so you use valid values."""
    return {
        "areas": crm_data.SR_AREAS,
        "severities": crm_data.SR_SEVERITIES,
        "statuses": crm_data.SR_STATUSES,
    }


# ---------------------------------------------------------------------------
# Write tools. These change data. In Stage 3 the agent must get a human's
# approval before it is allowed to call them.
# ---------------------------------------------------------------------------

@mcp.tool()
def create_service_request(account_id: str, contact_id: str, area: str, sub_area: str,
                           severity: str, abstract: str, description: str) -> dict:
    """WRITE: create a new service request on an account. The contact must
    belong to that account. area/sub_area/severity must be picklist values
    (see get_picklists). abstract is a one-line summary. New SRs start Open."""
    return crm_data.create_service_request(
        account_id, contact_id, area, sub_area, severity, abstract, description
    )


@mcp.tool()
def update_service_request_status(sr_number: str, new_status: str, comment: str) -> dict:
    """WRITE: change the status of a service request and record why.
    new_status must be one of: Open, In Progress, Pending Customer, Closed."""
    return crm_data.update_service_request_status(sr_number, new_status, comment)


if __name__ == "__main__":
    crm_data.init_db()  # create + seed crm.db on first run
    print("CRM MCP server on http://127.0.0.1:8000/mcp  (Ctrl+C to stop)")
    mcp.run(transport="streamable-http")
