"""
try_server.py - talk to the MCP server directly, with no AI involved.

This is how you prove the integration layer works on its own before an agent
is put on top (in interviews: "I test the tools deterministically first").

Run the server in one terminal (python mcp_server.py), then this in another:
    python try_server.py
"""

import asyncio
import json
import os

from dotenv import load_dotenv

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

load_dotenv()
SERVER_URL = os.getenv("MCP_SERVER_URL", "http://127.0.0.1:8000/mcp")
# Since Stage 3 the server needs an API key. Remove this header to see a 401.
HEADERS = {"X-API-Key": os.getenv("MCP_API_KEY", "")}


async def call(session: ClientSession, tool: str, **args):
    """Call one tool and print the result as pretty JSON."""
    result = await session.call_tool(tool, args)
    print(f"\n>>> {tool}({args})")
    if result.isError:
        print("ERROR:", result.content[0].text)
        return None
    # Lists come back as "structured content" wrapped in {"result": [...]};
    # a single dict comes back as JSON text. Handle both.
    if result.structuredContent is not None:
        data = result.structuredContent.get("result", result.structuredContent)
    else:
        data = json.loads(result.content[0].text)
    print(json.dumps(data, indent=2))
    return data


async def main():
    async with streamablehttp_client(SERVER_URL, headers=HEADERS) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()

            # 1. Discovery: what can this server do? (what an agent sees first)
            tools = await session.list_tools()
            print("Tools offered by the server:")
            for t in tools.tools:
                print(f"  - {t.name}: {t.description.splitlines()[0]}")

            # 2. A typical read journey: find an account, then its SRs
            accounts = await call(session, "search_accounts", name_contains="Bluebell")
            account_id = accounts[0]["row_id"]
            await call(session, "get_account", account_id=account_id)
            await call(session, "list_service_requests", account_id=account_id)

            # 3. Validation: the server refuses a value not in the picklist
            await call(session, "update_service_request_status",
                       sr_number="1-0000000", new_status="Resolved", comment="test")


if __name__ == "__main__":
    asyncio.run(main())
