from __future__ import annotations

import json
from typing import Any


def text(content: Any) -> str:
    if isinstance(content, str):
        return content
    return " ".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in content)


def tool_json(content: Any) -> Any:
    """Parse MCP tool output (string or list of text blocks) into Python data."""
    if isinstance(content, list):
        items = []
        for b in content:
            t = b.get("text", "") if isinstance(b, dict) else str(b)
            try:
                items.append(json.loads(t))
            except json.JSONDecodeError:
                items.append(t)
        return items[0] if len(items) == 1 else items
    try:
        return json.loads(content)
    except (json.JSONDecodeError, TypeError):
        return content
