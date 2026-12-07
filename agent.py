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
black box. That matters for an architect because:
  * you can SEE and explain the control flow (see the diagram in README.md);
  * you can insert your own steps into it, e.g. the human-approval step we
    add in Stage 3 between "the LLM wants to call a write tool" and "the tool
    actually runs";
  * state is saved after every step (the "checkpointer"), so a run can pause
    for a human and resume later.

The graph in this file:

        START
          |
          v
     +---------+   LLM asked for a tool   +---------+
     |  agent  | -----------------------> |  tools  |
     | (LLM)   | <----------------------- | (MCP)   |
     +---------+     tool result          +---------+
          |
          | LLM gave a final answer
          v
         END

Run it (with the MCP server already running in another terminal):
    python agent.py
"""

import asyncio
import os

from dotenv import load_dotenv
from langchain.chat_models import init_chat_model
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_mcp_adapters.client import MultiServerMCPClient
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition

load_dotenv()  # read GOOGLE_API_KEY, MODEL, MCP_SERVER_URL from .env

MODEL = os.getenv("MODEL", "google_genai:gemini-3.6-flash")
MCP_SERVER_URL = os.getenv("MCP_SERVER_URL", "http://127.0.0.1:8000/mcp")

# The system prompt sets the agent's role and rules. Note it does NOT list the
# tools: those come from the MCP server, so adding a tool there needs no change
# here.
SYSTEM_PROMPT = """You are a helpful assistant for a customer service team.
You work with a Siebel-style CRM using the tools you have been given.
Rules:
- Look records up before you change them, and never guess IDs.
- Use get_picklists for valid values before creating or updating a service request.
- Before any change, say clearly what you are about to do.
- Keep answers short and use the customer's names, not just IDs."""


async def build_agent():
    """Connect to the MCP server, discover its tools and build the graph."""

    # 1. MCP client: one entry per server. We only have one, but an agent can
    #    combine tools from many servers (CRM, billing, knowledge base...).
    mcp_client = MultiServerMCPClient(
        {"crm": {"transport": "streamable_http", "url": MCP_SERVER_URL}}
    )
    tools = await mcp_client.get_tools()  # discovery: ask the server what it offers
    print(f"Connected to MCP server. Tools discovered: {[t.name for t in tools]}")

    # 2. The LLM. init_chat_model picks the provider from the "provider:model"
    #    string, so switching from Gemini to Claude is a change to .env only.
    #    bind_tools tells the model which tools it may ask for.
    llm = init_chat_model(MODEL, temperature=0).bind_tools(tools)

    # 3. The "agent" node: send the conversation so far to the LLM. The LLM
    #    replies with either a final answer or a request to call tool(s).
    async def call_llm(state: MessagesState):
        messages = [SystemMessage(SYSTEM_PROMPT)] + state["messages"]
        response = await llm.ainvoke(messages)
        return {"messages": [response]}  # appended to the conversation

    # 4. Wire up the graph.
    graph = StateGraph(MessagesState)   # state = the list of messages so far
    graph.add_node("agent", call_llm)
    graph.add_node("tools", ToolNode(tools))  # runs whatever tools the LLM asked for, via MCP
    graph.add_edge(START, "agent")
    # tools_condition: if the LLM's last message asks for a tool, go to
    # "tools"; otherwise we are done.
    graph.add_conditional_edges("agent", tools_condition)
    graph.add_edge("tools", "agent")    # after a tool runs, let the LLM look at the result

    # 5. The checkpointer saves state after each step. It is what gives the
    #    agent memory across turns of the chat, and in Stage 3 it lets a run
    #    pause for human approval and resume.
    return graph.compile(checkpointer=MemorySaver())


async def chat():
    agent = await build_agent()
    # Each conversation has a thread_id. Same id = same memory.
    config = {"configurable": {"thread_id": "demo-1"}}

    print("\nAsk about the CRM (or 'quit'). Try: 'What open service requests does Bluebell Telecom have?'\n")
    while True:
        question = input("You: ").strip()
        if question.lower() in ("quit", "exit", ""):
            break

        # stream_mode="updates" gives us each node's output as it happens, so
        # we can show the agent's reasoning steps, not just the final answer.
        async for step in agent.astream(
            {"messages": [HumanMessage(question)]}, config, stream_mode="updates"
        ):
            for node, update in step.items():
                message = update["messages"][-1]
                if node == "agent" and message.tool_calls:
                    for call in message.tool_calls:
                        print(f"  [agent wants to call] {call['name']}({call['args']})")
                elif node == "tools":
                    for m in update["messages"]:
                        print(f"  [tool result] {m.name}: {' '.join(m.text.split())[:120]}...")
                elif node == "agent":
                    print(f"\nAgent: {message.text}\n")


if __name__ == "__main__":
    asyncio.run(chat())
