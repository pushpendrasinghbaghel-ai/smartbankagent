"""Fault injection state for demo scenarios. One control point; downstream faults are pushed to the services."""
from __future__ import annotations

import logging
import os

import httpx
from opentelemetry import trace

log = logging.getLogger("faults")
tracer = trace.get_tracer("smartbankagent.faults")

CORE_URL = os.getenv("CORE_BANKING_URL", "http://127.0.0.1:8000")
FRAUD_URL = os.getenv("FRAUD_CHECK_URL", "http://127.0.0.1:8003")

AGENT_DEFAULTS = {
    "llm_latency_ms": 0,            # added to every LLM call (inside the LLM span for the mock model)
    "llm_error_rate": 0.0,          # probability an LLM call fails with a simulated 429 (agents retry up to 3x)
    "prompt_bloat": 0,              # appends N policy paragraphs to every system prompt (token/cost spike)
    "hallucinate_amounts": False,   # statement agent reports amounts ~12% too high (simulated hallucination)
    "agent_loop": False,            # statement agent keeps calling tools until max_steps (runaway loop)
    "misroute_rate": 0.0,           # supervisor sends this share of requests to the wrong agent
}
CORE_DEFAULTS = {"db_latency_ms": 0, "error_rate": 0.0}
FRAUD_DEFAULTS = {"latency_ms": 0, "error_rate": 0.0}

agent: dict = dict(AGENT_DEFAULTS)
core: dict = dict(CORE_DEFAULTS)
fraud: dict = dict(FRAUD_DEFAULTS)
active_scenario: str | None = None

BLOAT_PARAGRAPH = ("Policy reminder: all responses must comply with banking conduct rules, customer privacy requirements, "
                   "record-keeping obligations and the bank's tone-of-voice guidelines. ")


def snapshot() -> dict:
    return {"scenario": active_scenario, "agent": dict(agent), "core": dict(core), "fraud": dict(fraud)}


def active_names() -> list[str]:
    names = [k for k, v in agent.items() if v != AGENT_DEFAULTS[k]]
    names += [f"core.{k}" for k, v in core.items() if v != CORE_DEFAULTS[k]]
    names += [f"fraud.{k}" for k, v in fraud.items() if v != FRAUD_DEFAULTS[k]]
    return names


async def apply(*, agent_f: dict | None = None, core_f: dict | None = None, fraud_f: dict | None = None,
                scenario: str | None = None) -> dict:
    """Replace all faults with the given ones (anything unspecified goes back to normal) and push downstream."""
    global active_scenario
    agent.clear(); agent.update(AGENT_DEFAULTS, **(agent_f or {}))
    core.clear(); core.update(CORE_DEFAULTS, **(core_f or {}))
    fraud.clear(); fraud.update(FRAUD_DEFAULTS, **(fraud_f or {}))
    active_scenario = scenario
    async with httpx.AsyncClient(timeout=5) as c:
        for url, body in ((f"{CORE_URL}/admin/faults", core), (f"{FRAUD_URL}/admin/faults", fraud)):
            r = await c.post(url, json=body)
            r.raise_for_status()
    # A span + a log line make the change visible in both back ends as an annotation/marker.
    with tracer.start_as_current_span("admin.fault_change") as span:
        span.set_attribute("fault.scenario", scenario or "none")
        span.set_attribute("fault.active", ",".join(active_names()) or "none")
    log.warning("fault injection changed: scenario=%s active=%s", scenario or "none", active_names() or "none")
    return snapshot()
