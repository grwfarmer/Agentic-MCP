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
| 1 | MCP server exposing a Siebel-style CRM (accounts, contacts, service requests) | Done |
| 2 | LangGraph agent that discovers and calls the MCP tools | This PR |
| 3 | Human approval before writes, structured logging, API-key auth | Next |

## Files

| File | What it does |
|---|---|
| `crm_data.py` | Fake CRM in SQLite with Siebel conventions (ROW_IDs like `1-7XK2P`, SR numbers, picklists). The only place SQL lives. |
| `mcp_server.py` | Turns the CRM functions into MCP tools and serves them at `http://127.0.0.1:8000/mcp`. |
| `try_server.py` | Calls the tools directly, with no AI, to prove the integration layer works. |
| `agent.py` | The LangGraph agent: discovers the MCP tools and lets the LLM decide which to call. |
| `.env.example` | Template for your settings (API key, model, server URL). Copy it to `.env`. |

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

### Stage 2: talk to the agent

1. Get a free Gemini API key at <https://aistudio.google.com/apikey> (sign in with a Google account).
2. Copy `.env.example` to a new file called `.env` and paste your key after `GOOGLE_API_KEY=`.
   (`copy .env.example .env` on Windows, `cp .env.example .env` on Mac.) `.env` is in `.gitignore`,
   so your key is never committed.
3. Run `pip install -r requirements.txt` again to pick up the new packages.
4. With the server still running in the first terminal, run this in the second:

```bash
python agent.py
```

Things to try, one at a time, in the same chat:

- `What open service requests does Bluebell Telecom have?`
- `Who is the primary contact there?` (it remembers which account you meant)
- `Raise a high severity billing SR for Harbour Insurance about a refund request` (it will look up
  the account, contact and picklists first)

Each line starting `[agent wants to call]` is the LLM choosing a tool; `[tool result]` is the MCP
server answering. That trace is what you talk through in an interview.

Note: in this stage the agent can create and update SRs **without asking**. Stage 3 adds the
human-approval step that stops it.

If you see a "model not found" error, Google has renamed its models: pick a current Flash model in
AI Studio and change the `MODEL=` line in `.env`. If you see a 429 error, you have hit the free
tier's per-minute limit: wait a minute.

**Switching to Claude later:** `pip install langchain-anthropic`, add `ANTHROPIC_API_KEY=...` to
`.env`, and set `MODEL=anthropic:claude-sonnet-5-5`. No code changes.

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
- **An explicit LangGraph graph, not a prebuilt agent.** The agent is two nodes (LLM and tools) and
  a loop, written out in about 20 lines. You can point at exactly where a control goes, which is
  how the approval step slots in for Stage 3.

```mermaid
flowchart LR
    S([START]) --> A[agent node<br/>LLM decides]
    A -->|asks for a tool| T[tools node<br/>calls MCP server]
    T -->|result| A
    A -->|final answer| E([END])
```

- **Tools are discovered, not hard-coded.** The agent asks the MCP server what it offers at start-up.
  Add a tool to the server and the agent can use it with no change to `agent.py`.
- **Model is configuration.** `init_chat_model` reads `provider:model` from `.env`, so the same
  agent runs on Gemini, Claude or GPT. That avoids lock-in and lets you compare cost and quality.
- **A checkpointer saves state after every step.** That gives the chat its memory now, and in Stage
  3 it is what lets a run pause for a human and resume where it stopped.
- **Tool descriptions are part of the design.** The docstrings are what the model reads to choose
  a tool, so they are written for the model as carefully as an API spec is written for developers.
