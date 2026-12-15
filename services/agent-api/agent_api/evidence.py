"""Per-turn tool-call evidence, so evaluators can judge a whole turn from one span.

`begin()` is called when a chat turn starts; `run_tool_agent` calls `record()` for every tool call;
the API stamps the result on the turn span as `sba.tool_calls` / `sba.tools_called` (see main._finish)."""
from __future__ import annotations

import json
from contextvars import ContextVar

_calls: ContextVar[list | None] = ContextVar("sba_turn_tool_calls", default=None)
MAX_RESULT = 8000


def begin() -> None:
    _calls.set([])


def _plain(result) -> str:
    """MCP tools return [{'type': 'text', 'text': ...}, ...]; keep just the text."""
    if isinstance(result, list) and all(isinstance(x, dict) and "text" in x for x in result):
        return "\n".join(str(x["text"]) for x in result)
    return str(result)


def record(name: str, args, result, error: bool = False) -> None:
    calls = _calls.get()
    if calls is not None:  # no active turn (e.g. warm-up) -> nothing to record
        calls.append({"tool": name, "args": args, "result": _plain(result)[:MAX_RESULT], "error": error})


def summary() -> tuple[str, str]:
    """(comma-separated tool names, human/LLM-readable transcript) for the current turn."""
    calls = _calls.get() or []
    names = ", ".join(c["tool"] for c in calls) or "(none)"
    lines = [f"- {c['tool']}({json.dumps(c['args'], default=str)[:400]}) -> {'ERROR ' if c['error'] else ''}{c['result']}" for c in calls]
    return names, "\n".join(lines) or "(no tools were called)"
