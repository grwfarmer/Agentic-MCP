# Agentic-MCP

A small demo of an agentic integration pattern: an AI agent built with **LangGraph** works with a
**Siebel-style CRM** through an **MCP server**, with a human-approval step before any write,
structured logging and API-key authentication.

All CRM data is invented. Nothing connects to a real Siebel system.

## Architecture (target)

```mermaid
flowchart LR
    user([Service agent / user]) -->|asks in plain English| agent

    subgraph agentside [Agent process - Stage 2]
        agent[LangGraph agent<br/>LLM decides which tools to call]
        approve{{Human approval<br/>before any WRITE - Stage 3}}
        agent --> approve
    end

    subgraph serverside [MCP server process - Stage 1]
        auth[API-key check - Stage 3]
        tools[MCP tools<br/>search_accounts, get_account,<br/>list/get service requests,<br/>create SR, update SR status]
        layer[crm_data.py<br/>integration layer]
        auth --> tools --> layer
    end

    approve -->|MCP over HTTP| auth
    agent -->|read tools, no approval| auth
    layer --> db[(SQLite<br/>fake Siebel data:<br/>Account, Contact, SR)]

    logs[[Structured logs - Stage 3]]
    agent -.-> logs
    tools -.-> logs
```

**How to read it:** the agent never touches the database. It only sees the tools the MCP server
chooses to expose, which is the same principle as putting an API facade in front of Siebel. Swap
`crm_data.py` for real Siebel REST or EAI calls and nothing above it changes.

## Stages

| Stage | What it adds | Status |
|---|---|---|
| 1 | MCP server exposing a Siebel-style CRM (accounts, contacts, service requests) | This PR |
| 2 | LangGraph agent that discovers and calls the MCP tools | Next |
| 3 | Human approval before writes, structured logging, API-key auth | Later |

## Files (Stage 1)

| File | What it does |
|---|---|
| `crm_data.py` | Fake CRM in SQLite with Siebel conventions (ROW_IDs like `1-7XK2P`, SR numbers, picklists). The only place SQL lives. |
| `mcp_server.py` | Turns the CRM functions into MCP tools and serves them at `http://127.0.0.1:8000/mcp`. |
| `try_server.py` | Calls the tools directly, with no AI, to prove the integration layer works. |

## Run it locally

You need Python 3.11 or newer (`python --version`).

```bash
# 1. Get the code
git clone https://github.com/grwfarmer/Agentic-MCP.git
cd Agentic-MCP

# 2. Create a virtual environment (keeps the packages for this project separate)
python -m venv .venv
# Windows:
.venv\Scripts\activate
# Mac / Linux:
source .venv/bin/activate

# 3. Install the packages
pip install -r requirements.txt

# 4. Start the MCP server (leave this terminal running)
python mcp_server.py
```

Then open a **second** terminal, activate the same virtual environment (step 2), and run:

```bash
python try_server.py
```

You should see the list of seven tools, a search for "Bluebell Telecom", its contacts and service
requests, and finally an error, because the script deliberately tries to set an SR status that is
not in the picklist. That error is the server's validation working.

The first run creates `crm.db`. Delete it any time to reset the data.

### Optional: look at it in the MCP Inspector

If you have Node.js installed, `npx @modelcontextprotocol/inspector` opens a web page where you can
connect to `http://127.0.0.1:8000/mcp` (transport: Streamable HTTP) and click through the tools by
hand.

## Design choices you can defend

- **MCP rather than a bespoke API for the agent.** Write the integration once and any MCP-capable
  agent (LangGraph, Claude, Google ADK, Copilot Studio) can use it. Tool discovery is built in.
- **Streamable HTTP, not stdio.** The server runs as its own service, as it would in production,
  which is what makes network-level controls like API keys (Stage 3) meaningful.
- **Narrow, business-level tools.** `update_service_request_status`, not "run any SQL". The agent
  can only do what the tools allow, which is the main security control.
- **Validation in the server, not the prompt.** Picklist values are checked by code, so a model
  that invents "Resolved" is refused. Never rely on the LLM to enforce business rules.
- **Read and write tools are separated and labelled.** That sets up the human-approval rule in
  Stage 3: reads run freely, writes need a person to approve.
- **Tool descriptions are part of the design.** The docstrings are what the model reads to choose
  a tool, so they are written for the model as carefully as an API spec is written for developers.
