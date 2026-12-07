# Agentic-MCP

A small demo of an agentic integration pattern: an AI agent built with **LangGraph** works with a
**Siebel-style CRM** through an **MCP server**, with a human-approval step before any write,
structured logging and API-key authentication.

All CRM data is invented. Nothing connects to a real Siebel system.

## Architecture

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
| 2 | LangGraph agent that discovers and calls the MCP tools | Done |
| 3 | Human approval before writes, structured logging, API-key auth | Done |

## Files

| File | What it does |
|---|---|
| `crm_data.py` | Fake CRM in SQLite with Siebel conventions (ROW_IDs like `1-7XK2P`, SR numbers, picklists). The only place SQL lives. |
| `mcp_server.py` | Turns the CRM functions into MCP tools and serves them at `http://127.0.0.1:8000/mcp`. |
| `try_server.py` | Calls the tools directly, with no AI, to prove the integration layer works. |
| `agent.py` | The LangGraph agent: discovers the MCP tools and lets the LLM decide which to call. |
| `log_setup.py` | Structured JSON logging used by both the server and the agent. Writes to `logs/`. |
| `show_trace.py` | Merges agent and server logs to show one conversation end to end. |
| `.env.example` | Template for your settings (model, API keys, server URL). Copy it to `.env`. |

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

# 4. Create your settings file, then edit it (see the comments inside)
copy .env.example .env      # Windows
cp .env.example .env        # Mac / Linux

# 5. Start the MCP server (leave this terminal running)
python mcp_server.py
```

Since Stage 3 the server will not start without `MCP_API_KEYS` in `.env`. That is deliberate: it
refuses to run unprotected.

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
2. Paste it after `GOOGLE_API_KEY=` in your `.env`. `.env` is in `.gitignore`, so your keys are
   never committed.
3. With the server running in the first terminal, run this in the second:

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

If you see a "model not found" error, Google has renamed its models: pick a current Flash model in
AI Studio and change the `MODEL=` line in `.env`. If you see a 429 error, you have hit the free
tier's per-minute limit: wait a minute.

**Switching to Claude later:** `pip install langchain-anthropic`, add `ANTHROPIC_API_KEY=...` to
`.env`, and set `MODEL=anthropic:claude-sonnet-5-5`. No code changes.

### Stage 3: approval, logging and API keys

**Human approval.** Ask the agent to make a change, for example
`Raise a high severity billing SR for Harbour Insurance about a refund request`. When it gets to
the write, the agent stops and shows you exactly what it wants to send:

```
  *** APPROVAL NEEDED: the agent wants to change the CRM ***
    create_service_request
      account_id: 1-...
      severity: 2-High
      ...
  Approve? (y/n):
```

Answer `y` and the change is made. Answer `n`, give a reason, and the agent is told it was refused
and why; nothing reaches the CRM. Reads never ask for approval.

**API keys.** In the second terminal, put a wrong value in `MCP_API_KEY` in `.env` and run
`python try_server.py`. It fails with 401, and the server logs `auth_rejected`. Put the right key
back afterwards. With a valid key, the server's terminal shows which named client made each call,
for example `client=langgraph-agent`. The key itself is never logged.

**Logging and tracing.** Every LLM call, approval decision and tool call is written as JSON to
`logs/agent.jsonl` and `logs/mcp_server.jsonl`. After a chat, run:

```bash
python show_trace.py
```

It merges both files for your last session, using the session id that the agent sends to the
server, so you can see a conversation end to end: the question, each LLM decision with its
latency and tokens, each approval, and each call the server received.

### Optional: look at it in the MCP Inspector

If you have Node.js installed, `npx @modelcontextprotocol/inspector` opens a web page where you can
connect to `http://127.0.0.1:8000/mcp` (transport: Streamable HTTP) and click through the tools by
hand. Add a header `X-API-Key` with one of your keys, or the server will refuse it.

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
- **Human approval is a node in the graph, not a prompt instruction.** Telling an LLM "ask before
  changing anything" is a request it can ignore. Routing every write through the `human_approval`
  node is control flow it can't get around. LangGraph's `interrupt()` pauses the graph and saves
  its state, so in production the approver could answer minutes or hours later through Teams, a
  web page or a work queue.

```mermaid
flowchart LR
    S([START]) --> A[agent node<br/>LLM decides]
    A -->|read tools only| T[tools node<br/>calls MCP server]
    A -->|any write tool| H{{human_approval<br/>interrupt and wait}}
    H -->|approved| T
    H -->|rejected, with reason| A
    T -->|result| A
    A -->|final answer| E([END])
```

- **The server says which tools are writes, and the agent defaults to deny.** Tools carry the MCP
  `readOnlyHint` annotation. The agent asks for approval on anything *not* marked read-only, so a
  new tool that someone forgets to label gets the safe treatment.
- **Authentication sits in front of MCP.** The API-key check is HTTP middleware, so a bad request
  is refused before any MCP code runs. Keys map to named clients, so the audit log records *who*
  called, never the key itself. Keys are compared in constant time, and the server will not start
  without them (fail closed).
- **Audit and observability from day one.** Every tool call is logged as one JSON line with client,
  arguments, outcome and duration, in a form Splunk, Datadog or Azure Monitor can ingest. A
  correlation id (the agent's session id, sent as `X-Agent-Session`) joins agent and server logs,
  the same idea as a transaction id across an integration estate.
- **Tool descriptions are part of the design.** The docstrings are what the model reads to choose
  a tool, so they are written for the model as carefully as an API spec is written for developers.

## What I would add for production

These are deliberately left out to keep the demo small, and they're good to raise in an interview:

- **OAuth 2.1 instead of static API keys.** The MCP specification defines OAuth for HTTP servers.
  That gives per-user identity, token expiry and scopes (for example, a read-only scope), with keys
  held in a secrets vault such as Azure Key Vault rather than a `.env` file.
- **A durable checkpointer** (Postgres or Redis) so a run paused for approval survives a restart,
  and approvals delivered through Teams, Slack or a work queue rather than the terminal.
- **Tracing with OpenTelemetry or LangSmith,** instead of JSON files, for dashboards and alerts on
  latency, token cost, error rate and rejection rate.
- **Least privilege per client:** keys or scopes that limit which tools each client may call, plus
  rate limits on the server.
- **Evaluation:** a set of test questions with expected tool calls, run on every change, to catch
  a prompt or model change that makes the agent behave worse.
- **A real back end:** replace `crm_data.py` with calls to Siebel REST/EAI or an API gateway. The
  MCP tools and the agent stay the same.

## Troubleshooting

- `No API keys set`: copy `.env.example` to `.env` (step 4 above).
- 401 from the server: `MCP_API_KEY` must match one of the keys in `MCP_API_KEYS`.
- An `Error in standalone SSE writer ... ClosedResourceError` traceback in the server terminal when
  a client disconnects is noise from the MCP library and is harmless.
- To reset the CRM data, stop the server and delete `crm.db`. To clear the logs, delete `logs/`.
