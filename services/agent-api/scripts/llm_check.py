"""Check that the configured real model answers and supports tool calling (the agents need both).

Usage (from repo root, with the same env vars the service will use):
  .\\scripts\\run-service.ps1 services\\agent-api "uv run --package sba-agent-api python scripts/llm_check.py"
Prints model, latency, token usage and the tool call; never prints keys.
"""
import asyncio
import os
import time

os.environ.setdefault("OTEL_SDK_DISABLED", "true")  # a connectivity check, not a traced request

from langchain_core.messages import HumanMessage, SystemMessage  # noqa: E402
from langchain_core.tools import tool  # noqa: E402

from agent_api import config  # noqa: E402
from agent_api.llm import get_llm  # noqa: E402


@tool
def get_balance(account_id: str) -> str:
    """Get the balance of one account."""
    return "100.00"


async def main() -> None:
    model = config.model_for("statement")
    print(f"configured model for 'statement': {model}")
    if model == "mock":
        raise SystemExit("Model is 'mock'. Set SBA_LLM_MODEL (e.g. azure/<your-deployment-name>) first.")
    llm = get_llm("statement")
    t0 = time.time()
    plain = await llm.ainvoke([HumanMessage("Reply with exactly: OK")])
    print(f"1) plain call:  {time.time() - t0:.1f}s  reply={str(plain.content)[:60]!r}  usage={plain.usage_metadata}")
    t0 = time.time()
    tc = await llm.bind_tools([get_balance]).ainvoke(
        [SystemMessage("Use tools to answer. Default account: acc-1001."), HumanMessage("What is my balance?")])
    print(f"2) tool call:   {time.time() - t0:.1f}s  tool_calls={tc.tool_calls}")
    print("RESULT:", "OK, model supports tool calling" if tc.tool_calls else "WARNING: no tool call; agents will not work with this model")


asyncio.run(main())
