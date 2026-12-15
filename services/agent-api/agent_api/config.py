from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml

CONFIG_PATH = Path(os.getenv("SBA_AGENTS_CONFIG", Path(__file__).resolve().parents[1] / "config" / "agents.yaml"))


@lru_cache
def load() -> dict:
    return yaml.safe_load(CONFIG_PATH.read_text())


def model_for(agent: str) -> str:
    cfg = load()
    return (os.getenv(f"SBA_LLM_MODEL_{agent.upper()}") or os.getenv("SBA_LLM_MODEL")
            or (cfg["agents"].get(agent) or {}).get("model") or cfg["default_model"])


def enabled_agents() -> dict[str, dict]:
    return {k: v for k, v in load()["agents"].items() if k != "supervisor" and v.get("enabled")}
