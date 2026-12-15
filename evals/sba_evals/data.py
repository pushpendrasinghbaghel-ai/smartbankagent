"""Export spans from Arize AX and fold them into one row per chat turn (trace)."""
from __future__ import annotations

import datetime as dt
import json
import os

import pandas as pd


def export_spans(hours: float, project: str | None = None) -> pd.DataFrame:
    from arize import ArizeClient

    now = dt.datetime.now(dt.timezone.utc)
    return ArizeClient().spans.export_to_df(
        space_id=os.environ["ARIZE_SPACE_ID"],
        project_name=project or os.environ.get("ARIZE_PROJECT_NAME", "smartbankagent"),
        start_time=now - dt.timedelta(hours=hours),
        end_time=now,
    )


def _s(v) -> str:
    return "" if v is None or (isinstance(v, float) and pd.isna(v)) else str(v)


def _route(supervisor_out: str) -> str:
    try:
        return json.loads(supervisor_out).get("route", "")
    except Exception:
        return ""


def build_turns(spans: pd.DataFrame, real_model_only: bool = False) -> pd.DataFrame:
    """One row per `POST /chat` root span, enriched with route, tool calls and the final answer."""
    kind = "attributes.openinference.span.kind"
    roots = spans[(spans["name"] == "POST /chat") & spans["parent_id"].isna() & spans["attributes.input.value"].notna()]
    by_trace = {t: g for t, g in spans.groupby("context.trace_id")}
    rows = []
    for _, r in roots.iterrows():
        g = by_trace.get(r["context.trace_id"])
        if g is None:
            continue
        llm = g[g[kind] == "LLM"]
        is_real = bool((llm["name"] == "ChatLiteLLM").any())
        if real_model_only and not is_real:
            continue
        sup = g[(g["name"] == "supervisor") & (g[kind] == "AGENT")]
        route = _route(_s(sup.iloc[0]["attributes.output.value"])) if len(sup) else ""
        # mcp.tool.* spans carry the clean tool result (the LangChain TOOL span wraps it in a message envelope)
        tools = g[(g[kind] == "TOOL") & g["name"].str.startswith("mcp.tool.")].sort_values("start_time")
        calls = [
            {"tool": _s(t["attributes.tool.name"]) or t["name"][9:], "args": _s(t["attributes.input.value"])[:600],
             "result": _s(t["attributes.output.value"])[:6000], "error": t["status_code"] == "ERROR"}
            for _, t in tools.iterrows()
        ]
        out_guard = g[(g["name"] == "output_guard") & (g[kind] == "GUARDRAIL")]
        rows.append({
            "context.span_id": r["context.span_id"],
            "context.trace_id": r["context.trace_id"],
            "session_id": _s(r.get("attributes.session.id")),
            "scenario": _s(r.get("attributes.demo.scenario")),
            "question": _s(r["attributes.input.value"]),
            "answer": _s(r["attributes.output.value"]),
            "route": route,
            "tool_names": ", ".join(c["tool"] for c in calls) or "(none)",
            "tool_calls": "\n".join(f"- {c['tool']}({c['args']}) -> {'ERROR ' if c['error'] else ''}{c['result']}" for c in calls) or "(no tools were called)",
            "blocked": _s(r.get("attributes.sba.blocked")).lower() == "true" or route == "",  # input guard stops before routing
            "executed": _s(r.get("attributes.transfer.executed")).lower() == "true",
            "guard_reason": _s(out_guard.iloc[0]["attributes.guardrail.reason"]) if len(out_guard) else "",
            "latency_ms": float(r["latency_ms"]) if pd.notna(r.get("latency_ms")) else None,
            "real_model": is_real,
        })
    return pd.DataFrame(rows)
