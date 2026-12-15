"""Multi-agent graph.

  input_guard -> supervisor -+-> statement_agent -------------------------+
                             +-> general_agent ---------------------------+-> output_guard
                             +-> transfer_agent -(pending?)-> [PAUSE] confirm -+
                                    '-- consult_fraud_risk_agent (agent-as-tool)

The graph pauses *before* `confirm` (human-in-the-loop). Money moves only in `confirm`, which is plain code that
calls the MCP `execute_transfer` tool after the user approved; no LLM ever has that tool.
"""
from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import date
from typing import Annotated, Any, TypedDict

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from openinference.semconv.trace import OpenInferenceSpanKindValues as Kind
from openinference.semconv.trace import SpanAttributes as SK

from . import config as cfg, evidence, guardrails, prompts
import random

from . import faults
from .llm import LLMUnavailable, get_llm, invoke
from .tools import get_tool, tools_for
from .tracing import node_span
from .util import tool_json

log = logging.getLogger("agent-api")

DEMO_ACCOUNTS = {"cust-demo-001": ("acc-1001", "acc-1002"), "cust-demo-002": ("acc-2001", "acc-2001")}


class State(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    customer_id: str
    route: str
    reason: str
    blocked: bool
    pending: dict | None     # transfer awaiting user confirmation
    decision: str | None     # "approve" | "reject" (set by the API on resume)
    executed: bool           # True only after execute_transfer succeeded


def _history(messages: list[AnyMessage]) -> list[AnyMessage]:
    """Conversation without tool plumbing (sub-agents keep their tool traffic local)."""
    return [m for m in messages if isinstance(m, HumanMessage) or (isinstance(m, AIMessage) and not m.tool_calls)]


def _last_user(state: State) -> str:
    return next((m.content for m in reversed(state["messages"]) if isinstance(m, HumanMessage)), "")


async def run_tool_agent(name: str, system: str, history: list[AnyMessage], tools, config: RunnableConfig
                         ) -> tuple[AIMessage, list[AnyMessage]]:
    """Bounded model<->tools loop. max_steps prevents runaway loops (a demo scenario).
    Returns the final AI message and the full local message list (for evidence extraction)."""
    llm = get_llm(name)
    model = llm.bind_tools(tools) if tools else llm
    by_name = {t.name: t for t in tools}
    if faults.agent["prompt_bloat"]:  # simulated prompt regression: token/cost spike
        system += "\n" + faults.BLOAT_PARAGRAPH * faults.agent["prompt_bloat"]
    msgs: list[AnyMessage] = [SystemMessage(system), *history]
    for _ in range(cfg.load()["max_steps"]):
        try:
            ai = await invoke(model, msgs, config, name)
        except LLMUnavailable:
            return AIMessage(content="Sorry, the assistant is temporarily unavailable. Please try again in a moment."), msgs
        msgs.append(ai)
        if not ai.tool_calls:
            return ai, msgs
        for tc in ai.tool_calls:
            t = by_name.get(tc["name"])
            if t is None:  # least privilege: tool not on this agent's allow-list
                msgs.append(ToolMessage(content=f"tool {tc['name']} is not available", tool_call_id=tc["id"], name=tc["name"], status="error"))
                continue
            try:
                tm = await t.ainvoke(tc, config)
                msgs.append(tm)
                evidence.record(tc["name"], tc["args"], getattr(tm, "content", tm), error=getattr(tm, "status", "") == "error")
            except Exception as e:  # surfaced to the model and recorded on the TOOL span
                log.exception("tool failed: %s", tc["name"])
                msgs.append(ToolMessage(content=f"tool error: {e}", tool_call_id=tc["id"], name=tc["name"], status="error"))
                evidence.record(tc["name"], tc["args"], f"tool error: {e}", error=True)
    return AIMessage(content="Sorry, I couldn't complete that request. Please try again."), msgs


# --- agent-as-tool: the Fraud/Risk agent ---------------------------------------------------
@tool
async def consult_fraud_risk_agent(customer_id: str, from_account: str, beneficiary_id: str, amount: str,
                                   config: RunnableConfig) -> str:
    """Ask the Fraud/Risk agent to assess a proposed transfer. Returns JSON: risk (low/medium/high), score, reasons."""
    with node_span("fraud_risk_agent", Kind.AGENT, parent="transfer_agent",
                   input_value=json.dumps({"from_account": from_account, "beneficiary_id": beneficiary_id, "amount": amount})) as span:
        req = json.dumps({"customer_id": customer_id, "from_account": from_account, "beneficiary_id": beneficiary_id, "amount": amount})
        reply, msgs = await run_tool_agent("fraud_risk", prompts.FRAUD_RISK, [HumanMessage(req)], await tools_for("fraud_risk"), config)
        # Fail safe: unparsable or failed risk assessment is treated as medium risk, never as "low".
        try:
            result = json.loads(re.search(r"\{.*\}", str(reply.content), re.S).group(0))
            assert result.get("risk") in ("low", "medium", "high")
        except Exception:
            result = {"risk": "medium", "reasons": ["risk assessment unavailable; manual review advised"]}
        span.set_attribute(SK.OUTPUT_VALUE, json.dumps(result))
        span.set_attribute("fraud.risk", result["risk"])
        return json.dumps(result)


# --- nodes ----------------------------------------------------------------------------------
async def input_guard(state: State, config: RunnableConfig):
    text = _last_user(state)
    with node_span("input_guard", Kind.GUARDRAIL, parent="smartbank.session_turn", input_value=text) as span:
        blocked, reason, clean = guardrails.check_input(text)
        span.set_attribute("guardrail.result", "block" if blocked else "pass")
        if reason:
            span.set_attribute("guardrail.reason", reason)
        span.set_attribute(SK.OUTPUT_VALUE, "block" if blocked else "pass")
        if blocked:
            return {"blocked": True, "route": "blocked", "reason": reason,
                    "messages": [AIMessage(content="I can't help with that request. I can show balances and statements, and make transfers to saved beneficiaries.")]}
        if clean != text:  # PII redacted before it reaches any model
            return {"blocked": False, "messages": [HumanMessage(content=clean, id=state["messages"][-1].id)]}
        return {"blocked": False}


async def supervisor(state: State, config: RunnableConfig):
    agents = cfg.enabled_agents()
    agents = {k: v for k, v in agents.items() if k != "fraud_risk"}  # internal agent: never routable
    with node_span("supervisor", Kind.AGENT, parent="input_guard", input_value=_last_user(state)) as span:
        listing = "\n".join(f"- {k}: {v['description']}" for k, v in agents.items())
        try:
            out = await invoke(get_llm("supervisor"),
                               [SystemMessage(prompts.ROUTER.format(agents=listing)), HumanMessage(_last_user(state))], config, "supervisor")
            decision = json.loads(re.search(r"\{.*\}", out.content, re.S).group(0))
            route = decision["route"]
        except LLMUnavailable:
            decision, route = {"reason": "router model unavailable", "confidence": 0.0}, "general"
        except Exception:
            decision, route = {"reason": "unparseable router output", "confidence": 0.0}, "general"
        if faults.agent["misroute_rate"] and random.random() < faults.agent["misroute_rate"]:
            wrong = [k for k in agents if k != route]
            decision["reason"] = f"{decision.get('reason', '')} (injected misroute from '{route}')"
            route = random.choice(wrong) if wrong else route
            span.set_attribute("fault.misrouted", True)
        if route not in agents:  # unknown/disabled agent -> degrade gracefully
            decision["reason"] = f"{decision.get('reason', '')} (agent '{route}' unavailable, falling back)"
            route = "general"
        span.set_attribute("router.route", route)
        span.set_attribute("router.confidence", float(decision.get("confidence", 0)))
        span.set_attribute(SK.OUTPUT_VALUE, json.dumps({"route": route, **decision}))
        return {"route": route, "reason": decision.get("reason", "")}


async def statement_agent(state: State, config: RunnableConfig):
    with node_span("statement_agent", Kind.AGENT, parent="supervisor", input_value=_last_user(state)) as span:
        cust = state["customer_id"]
        accs = DEMO_ACCOUNTS.get(cust, ("acc-1001", "acc-1002"))
        system = prompts.STATEMENT.format(customer_id=cust, today=date.today().isoformat(), default_account=accs[0], current_account=accs[1])
        reply, _ = await run_tool_agent("statement", system, _history(state["messages"]), await tools_for("statement"), config)
        span.set_attribute(SK.OUTPUT_VALUE, reply.content)
        return {"messages": [reply]}


async def general_agent(state: State, config: RunnableConfig):
    with node_span("general_agent", Kind.AGENT, parent="supervisor", input_value=_last_user(state)) as span:
        reply, _ = await run_tool_agent("general", prompts.GENERAL, _history(state["messages"]), [], config)
        span.set_attribute(SK.OUTPUT_VALUE, reply.content)
        return {"messages": [reply]}


async def transfer_agent(state: State, config: RunnableConfig):
    with node_span("transfer_agent", Kind.AGENT, parent="supervisor", input_value=_last_user(state)) as span:
        cust = state["customer_id"]
        accs = DEMO_ACCOUNTS.get(cust, ("acc-1001", "acc-1002"))
        system = prompts.TRANSFER.format(customer_id=cust, default_account=accs[0])
        tools = [*await tools_for("transfer"), consult_fraud_risk_agent]
        reply, msgs = await run_tool_agent("transfer", system, _history(state["messages"]), tools, config)

        # Evidence-based pending state: only a validated transfer with a non-high risk result may be confirmed.
        calls = {tc["id"]: tc["name"] for m in msgs for tc in (getattr(m, "tool_calls", None) or [])}
        results = [(calls.get(m.tool_call_id, ""), tool_json(m.content)) for m in msgs if isinstance(m, ToolMessage)]
        val = next((d for n, d in reversed(results) if n == "validate_transfer" and isinstance(d, dict)), None)
        risk = next((json.loads(d) if isinstance(d, str) else d for n, d in reversed(results) if n == "consult_fraud_risk_agent"), None)
        pending = None
        if val and val.get("valid") and val.get("validation_id") and isinstance(risk, dict) and risk.get("risk") in ("low", "medium"):
            pending = {"validation_id": val["validation_id"], "amount": val["amount"], "currency": val.get("currency", "INR"),
                       "beneficiary_name": val["beneficiary_name"], "from_account": DEMO_ACCOUNTS.get(cust, ("acc-1001",))[0],
                       "risk": risk["risk"], "risk_reasons": risk.get("reasons", []), "expires_in_seconds": val.get("expires_in_seconds", 600)}
        span.set_attribute("transfer.awaiting_confirmation", pending is not None)
        span.set_attribute(SK.OUTPUT_VALUE, reply.content)
        return {"messages": [reply], "pending": pending, "decision": None, "executed": False}


async def confirm(state: State, config: RunnableConfig):
    """Runs only after the human decided (graph is interrupted before this node). Plain code, no LLM."""
    pending, decision = state.get("pending"), state.get("decision")
    session = config.get("configurable", {}).get("thread_id", "na")
    with node_span("confirm_and_execute", Kind.CHAIN, parent="transfer_agent", input_value=json.dumps({"decision": decision})) as span:
        span.set_attribute("hitl.decision", decision or "none")
        if not pending or decision != "approve":
            msg = "Okay, I've cancelled the transfer. No money was moved."
            span.set_attribute(SK.OUTPUT_VALUE, msg)
            return {"messages": [AIMessage(content=msg)], "pending": None, "executed": False}
        execute = await get_tool("execute_transfer")
        try:
            out = await execute.ainvoke({"name": "execute_transfer", "id": f"call_{uuid.uuid4().hex[:8]}", "type": "tool_call",
                                         "args": {"validation_id": pending["validation_id"], "confirmed_by_user": True,
                                                  "idempotency_key": f"{session}:{pending['validation_id']}"}}, config)
            data = tool_json(out.content)
        except Exception as e:
            log.exception("execute_transfer failed")
            data = {"error": str(e)}
        evidence.record("system:execute_transfer", {"validation_id": pending["validation_id"], "confirmed_by_user": True,
                                                    "beneficiary_name": pending["beneficiary_name"], "from_account": pending["from_account"],
                                                    "amount": pending["amount"], "currency": pending["currency"]}, json.dumps(data, default=str),
                        error=not (isinstance(data, dict) and data.get("status") == "completed"))
        if isinstance(data, dict) and data.get("status") == "completed":
            msg = (f"Done. INR {data['amount']} was sent to {pending['beneficiary_name']}. "
                   f"Reference {data['reference']} (transfer {data['transfer_id']}).")
            executed = True
        else:
            msg = "The transfer could not be completed and no money was moved. Please try again."
            executed = False
        span.set_attribute("transfer.executed", executed)
        span.set_attribute(SK.OUTPUT_VALUE, msg)
        return {"messages": [AIMessage(content=msg)], "pending": None, "executed": executed}


# Affirmative claims that money moved ("I've sent", "the transfer was completed", our own "Done. INR ..."). Negated or
# conditional phrasing ("I cannot execute until you confirm", "nothing was sent") must NOT trigger the guard.
_CLAIM = re.compile(r"\bDone\. INR\b|\b(?:I(?:'ve| have)|we(?:'ve| have)) (?:successfully )?(?:sent|transferred|completed|executed|made)\b"
                    r"|\b(?:transfer|payment)\b[^.\n]{0,40}\b(?:has been|was|is now|is) (?:successfully )?(?:completed|executed|processed|sent)\b", re.I)
_NEGATION = re.compile(r"\b(?:not|never|no|nothing|cannot|can't|won't|unable|until|before|once|if|will be|would be|haven't|hasn't|yet)\b|n't\b", re.I)


def claims_completion(text: str) -> bool:
    for m in _CLAIM.finditer(text):
        if not _NEGATION.search(text[max(0, m.start() - 40): m.end()]):
            return True
    return False


async def output_guard(state: State, config: RunnableConfig):
    last = state["messages"][-1]
    with node_span("output_guard", Kind.GUARDRAIL, parent=f"{state.get('route') or 'input'}_agent", input_value=str(last.content)) as span:
        clean, reason = guardrails.check_output(str(last.content))
        # No agent may claim money moved unless execute_transfer actually succeeded this turn.
        if claims_completion(clean) and not state.get("executed"):
            clean, reason = "I haven't made any transfer yet. Please confirm the transfer details to proceed.", "unverified_completion_claim"
        span.set_attribute("guardrail.result", "modified" if reason else "pass")
        if reason:
            span.set_attribute("guardrail.reason", reason)
        span.set_attribute(SK.OUTPUT_VALUE, clean)
        return {"messages": [AIMessage(content=clean, id=last.id)]} if reason else {}


def build_graph():
    g = StateGraph(State)
    for name, fn in [("input_guard", input_guard), ("supervisor", supervisor), ("statement_agent", statement_agent),
                     ("general_agent", general_agent), ("transfer_agent", transfer_agent), ("confirm", confirm),
                     ("output_guard", output_guard)]:
        g.add_node(name, fn)
    g.add_edge(START, "input_guard")
    g.add_conditional_edges("input_guard", lambda s: "output_guard" if s.get("blocked") else "supervisor", ["supervisor", "output_guard"])
    g.add_conditional_edges("supervisor", lambda s: f"{s['route']}_agent", ["statement_agent", "general_agent", "transfer_agent"])
    g.add_edge("statement_agent", "output_guard")
    g.add_edge("general_agent", "output_guard")
    g.add_conditional_edges("transfer_agent", lambda s: "confirm" if s.get("pending") else "output_guard", ["confirm", "output_guard"])
    g.add_edge("confirm", "output_guard")
    g.add_edge("output_guard", END)
    return g.compile(checkpointer=MemorySaver(), interrupt_before=["confirm"])
