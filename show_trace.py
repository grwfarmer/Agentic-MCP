"""
show_trace.py - follow one agent session across both components.

The agent and the MCP server write separate log files, but every line from
one conversation carries the same session id. This script merges them in
time order: the user's question, each LLM decision, each approval, and each
call the server actually received. That end-to-end view is what
"observability" means for an agent.

    python show_trace.py            # the most recent session
    python show_trace.py 1a2b3c4d   # a specific session id
"""

import json
import sys
from pathlib import Path

LOG_DIR = Path(__file__).parent / "logs"


def read(name: str) -> list[dict]:
    path = LOG_DIR / f"{name}.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


agent_lines = read("agent")
server_lines = read("mcp_server")
if not agent_lines:
    sys.exit("No agent logs yet. Run agent.py first.")

session = sys.argv[1] if len(sys.argv) > 1 else agent_lines[-1]["session"]
events = [e for e in agent_lines if e.get("session") == session]
events += [e for e in server_lines if e.get("agent_session") == session]
events.sort(key=lambda e: e["time"])

print(f"Trace for session {session}\n")
for e in events:
    clock = e["time"][11:23]
    who = "AGENT " if e["component"] == "agent" else "SERVER"
    if e["event"] == "user_question":
        detail = f'user asked: "{e["text"]}"'
    elif e["event"] == "llm_call":
        wants = ", ".join(e["tool_calls"]) or "final answer"
        detail = f'LLM ({e["latency_ms"]} ms, {e["input_tokens"]} in / {e["output_tokens"]} out tokens) -> {wants}'
    elif e["event"] == "approval_decision":
        verdict = "APPROVED" if e["approved"] else f'REJECTED ({e["reason"]})'
        detail = f'human {verdict}: {", ".join(e["tools"])}'
    elif e["event"] == "tool_call":
        detail = f'{e["client"]} called {e["tool"]} -> {e["outcome"]} ({e["duration_ms"]} ms)'
    else:
        detail = e["event"]
    print(f"{clock}  {who}  {detail}")
