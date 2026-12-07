"""
agent.py - a LangGraph agent that uses the CRM through the MCP server.

The big idea
------------
The agent does not know anything about our CRM in advance. At start-up it
connects to the MCP server, asks which tools exist, and hands those tool
descriptions to the LLM. The LLM then decides, step by step, which tool to
call to answer the user. This is the "ReAct" loop: reason -> act -> observe
-> reason again, until it can answer.

Why LangGraph
-------------
LangGraph makes that loop an explicit graph of nodes and edges, instead of a
black box. You can see and explain the control flow, insert your own steps
into it, and because state is saved after every step (the "checkpointer"), a
run can pause for a human and resume later.

The graph in this file (Stage 3):

        START
          |
          v
     +---------+  read tools only   +---------+
     |  agent  | -----------------> |  tools  |
     |  (LLM)  | <----------------- |  (MCP)  |
     +---------+    tool result     +---------+
       |     |                           ^
       |     | any WRITE tool            | approved
       |     v                           |
       |  +----------------+-------------+
       |  | human_approval |  rejected: tell the LLM "no" and why,
       |  |  (interrupt)   |  then back to the agent node
       |  +----------------+
       |
       | final answer
       v
      END

Stage 3 also adds: API key sent to the MCP server, a session id that links
agent logs to server logs, and structured logs of every LLM call, tool call
and approval decision (logs/agent.jsonl).

Run it (with the MCP server already running in another terminal):
    python agent.py
"""

import asyncio
import os
import time
import uuid
from typing import Literal

from dotenv import load_dotenv
from langchain.chat_models import init_chat_model
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_mcp_adapters.client import MultiServerMCPClient
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.types import Command, interrupt

from log_setup import get_logger, log_event

load_dotenv()  # read settings from .env
log = get_logger("agent", console=False)  # file only, so the chat stays readable

MODEL = os.getenv("MODEL", "google_genai:gemini-3.6-flash")
MCP_SERVER_URL = os.getenv("MCP_SERVER_URL", "http://127.0.0.1:8000/mcp")
MCP_API_KEY = os.getenv("MCP_API_KEY", "")

# One id per run of this program. It is sent to the MCP server in a header and
# written into both sides' logs, so you can follow one conversation end to end
# (a "correlation id", as in any integration platform).
SESSION_ID = uuid.uuid4().hex[:8]

SYSTEM_PROMPT = """You are a helpful assistant for a customer service team.
You work with a Siebel-style CRM using the tools you have been given.
Rules:
- Look records up before you change them, and never guess IDs.
- Use get_picklists for valid values before creating or updating a service request.
- Changes need a human's approval. If a change is rejected, do not retry it;
  tell the user it was not made and why.
- Keep answers short and use the customer's names, not just IDs."""


def needs_approval(tool) -> bool:
    """A tool needs approval unless the MCP server declared it read-only.
    This is 'default deny': a new tool the server forgot to label is treated
    as a write, so the safe mistake is made, never the unsafe one."""
    return not (tool.metadata or {}).get("readOnlyHint", False)


async def build_agent():
    """Connect to the MCP server, discover its tools and build the graph."""

    # 1. MCP client. The API key and session id go in HTTP headers on every call.
    mcp_client = MultiServerMCPClient({
        "crm": {
            "transport": "streamable_http",
            "url": MCP_SERVER_URL,
            "headers": {"X-API-Key": MCP_API_KEY, "X-Agent-Session": SESSION_ID},
        }
    })
    tools = await mcp_client.get_tools()  # discovery: ask the server what it offers
    write_tools = {t.name for t in tools if needs_approval(t)}
    log_event(log, "agent_start", session=SESSION_ID, model=MODEL,
              tools=[t.name for t in tools], need_approval=sorted(write_tools))

    # 2. The LLM. "provider:model" comes from .env, so switching provider
    #    needs no code change. bind_tools tells the model what it may call.
    llm = init_chat_model(MODEL, temperature=0).bind_tools(tools)

    # 3. Node: the LLM looks at the conversation and answers or asks for tools.
    async def call_llm(state: MessagesState):
        started = time.perf_counter()
        response = await llm.ainvoke([SystemMessage(SYSTEM_PROMPT)] + state["messages"])
        usage = response.usage_metadata or {}
        log_event(log, "llm_call", session=SESSION_ID, model=MODEL,
                  latency_ms=round((time.perf_counter() - started) * 1000),
                  input_tokens=usage.get("input_tokens"),
                  output_tokens=usage.get("output_tokens"),
                  tool_calls=[c["name"] for c in response.tool_calls])
        return {"messages": [response]}

    # 4. Routing after the LLM: finished, safe reads, or something needing approval.
    def route_after_llm(state: MessagesState) -> Literal["tools", "human_approval", "__end__"]:
        calls = state["messages"][-1].tool_calls
        if not calls:
            return END
        if any(c["name"] in write_tools for c in calls):
            return "human_approval"
        return "tools"

    # 5. Node: human approval. interrupt() PAUSES the whole graph here and saves
    #    its state. The program shows the pending change to a person, and
    #    resumes the graph with their answer, which interrupt() then returns.
    #    In production the "person" could be a web page, Teams/Slack message or
    #    a work queue; the graph doesn't care how long they take.
    def human_approval(state: MessagesState) -> Command[Literal["tools", "agent"]]:
        calls = state["messages"][-1].tool_calls
        decision = interrupt({"pending_changes": calls})   # <-- waits here

        log_event(log, "approval_decision", session=SESSION_ID,
                  approved=decision["approved"], reason=decision.get("reason", ""),
                  tools=[c["name"] for c in calls])
        if decision["approved"]:
            return Command(goto="tools")   # run the tool calls exactly as shown

        # Rejected: answer each tool call with a refusal so the LLM knows the
        # change was NOT made, and why. Nothing is sent to the CRM.
        refusals = [
            ToolMessage(
                content=f"REJECTED by human reviewer. Reason: {decision.get('reason') or 'none given'}. "
                        "The change was not made.",
                tool_call_id=c["id"], name=c["name"])
            for c in calls
        ]
        return Command(goto="agent", update={"messages": refusals})

    # 6. Wire up the graph.
    graph = StateGraph(MessagesState)
    graph.add_node("agent", call_llm)
    graph.add_node("tools", ToolNode(tools))
    graph.add_node("human_approval", human_approval)
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", route_after_llm)
    graph.add_edge("tools", "agent")

    # The checkpointer saves state after each step: chat memory, and what lets
    # the graph pause at interrupt() and resume. MemorySaver keeps it in RAM;
    # production would use Postgres/Redis so a pause survives a restart.
    return graph.compile(checkpointer=MemorySaver())


def ask_human(pending_changes: list[dict]) -> dict:
    """Show the pending change(s) and ask the person at the keyboard."""
    print("\n  *** APPROVAL NEEDED: the agent wants to change the CRM ***")
    for call in pending_changes:
        print(f"    {call['name']}")
        for field, value in call["args"].items():
            print(f"      {field}: {value}")
    answer = input("  Approve? (y/n): ").strip().lower()
    if answer == "y":
        return {"approved": True}
    return {"approved": False, "reason": input("  Reason for rejecting: ").strip()}


async def run_turn(agent, graph_input, config):
    """Stream one turn of the graph, printing each step as it happens."""
    async for step in agent.astream(graph_input, config, stream_mode="updates"):
        for node, update in step.items():
            if node == "__interrupt__" or not update:
                continue  # the pause itself; handled in chat()
            message = update["messages"][-1]
            if node == "agent" and message.tool_calls:
                for call in message.tool_calls:
                    print(f"  [agent wants to call] {call['name']}({call['args']})")
            elif node == "tools":
                for m in update["messages"]:
                    print(f"  [tool result] {m.name}: {' '.join(m.text.split())[:120]}...")
            elif node == "agent":
                print(f"\nAgent: {message.text}\n")


async def chat():
    agent = await build_agent()
    config = {"configurable": {"thread_id": SESSION_ID}}  # same id = same memory

    print(f"\nSession {SESSION_ID}. Ask about the CRM (or 'quit').")
    print("Try: 'What open service requests does Bluebell Telecom have?'\n")
    while True:
        question = input("You: ").strip()
        if question.lower() in ("quit", "exit", ""):
            break
        log_event(log, "user_question", session=SESSION_ID, text=question)
        await run_turn(agent, {"messages": [HumanMessage(question)]}, config)

        # If the graph paused at an interrupt, ask the human and resume it.
        # (Loop, because the agent might want a second change afterwards.)
        while (state := await agent.aget_state(config)).interrupts:
            decision = ask_human(state.interrupts[0].value["pending_changes"])
            await run_turn(agent, Command(resume=decision), config)


if __name__ == "__main__":
    asyncio.run(chat())
