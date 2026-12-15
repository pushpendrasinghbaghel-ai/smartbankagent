"""Loads banking tools from the MCP server and exposes per-agent allow-lists (least privilege)."""
from __future__ import annotations

import asyncio
import os

from langchain_core.tools import BaseTool
from langchain_mcp_adapters.client import MultiServerMCPClient

from . import config

MCP_URL = os.getenv("BANKING_MCP_URL", "http://127.0.0.1:8001/mcp")
_lock = asyncio.Lock()
_tools: dict[str, BaseTool] | None = None


async def _all_tools() -> dict[str, BaseTool]:
    global _tools
    async with _lock:
        if _tools is None:
            client = MultiServerMCPClient({"banking": {"url": MCP_URL, "transport": "streamable_http"}})
            _tools = {t.name: t for t in await client.get_tools()}
        return _tools


async def tools_for(agent: str) -> list[BaseTool]:
    allowed = (config.load()["agents"].get(agent) or {}).get("tools", [])
    all_tools = await _all_tools()
    return [all_tools[n] for n in allowed if n in all_tools]


async def get_tool(name: str) -> BaseTool:
    """Fetch one tool by name (used by deterministic graph nodes, bypassing LLM allow-lists)."""
    return (await _all_tools())[name]
