"""agent-api: HTTP entrypoint for the SmartBankAgent multi-agent graph."""
from __future__ import annotations

import logging
import os
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from langchain_core.messages import HumanMessage
from openinference.instrumentation import get_attributes_from_context, using_attributes
from openinference.semconv.trace import OpenInferenceSpanKindValues as Kind
from openinference.semconv.trace import SpanAttributes as SK
from opentelemetry import metrics, trace
from pydantic import BaseModel

from sba_telemetry import init_telemetry, instrument_fastapi

init_telemetry("agent-api")
from openinference.instrumentation.langchain import LangChainInstrumentor  # noqa: E402
from openinference.instrumentation.mcp import MCPInstrumentor  # noqa: E402

LangChainInstrumentor().instrument()
MCPInstrumentor().instrument()

from . import evidence, faults  # noqa: E402
from .admin import router as admin_router  # noqa: E402
from . import config as cfg  # noqa: E402
from .graph import build_graph  # noqa: E402
from .tracing import node_span  # noqa: E402

log = logging.getLogger("agent-api")
tracer = trace.get_tracer("smartbankagent.agent-api.feedback")
feedback_counter = metrics.get_meter("smartbankagent.agent-api").create_counter("sba.feedback", description="User feedback by label")
@asynccontextmanager
async def lifespan(_: FastAPI):
    """Warm up so the first user request is not a 30 s cold start (LLM library import, MCP tool load, TLS to the model)."""
    if os.getenv("SBA_WARMUP", "true").lower() != "false":
        t0 = time.time()
        try:
            from .llm import get_llm
            from .tools import tools_for

            await tools_for("statement")                      # opens the MCP connection and loads tool schemas
            if cfg.model_for("supervisor") != "mock":
                await get_llm("supervisor").ainvoke("ping")    # a few tokens: imports the LLM library, warms DNS/TLS
            log.info("warm-up done in %.1fs", time.time() - t0)
        except Exception as e:  # noqa: BLE001 - never block startup; the first request will retry lazily
            log.warning("warm-up skipped: %s", e)
    yield


app = FastAPI(title="agent-api", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173"], allow_methods=["*"], allow_headers=["*"],
                   expose_headers=["traceparent"])
instrument_fastapi(app)
app.include_router(admin_router)
graph = build_graph()


class ChatRequest(BaseModel):
    message: str
    session_id: str | None = None
    customer_id: str = "cust-demo-001"
    channel: str = "web"               # "web" | "loadgen" | ... (lets you filter synthetic traffic in either tool)


class ConfirmRequest(BaseModel):
    session_id: str
    approve: bool
    customer_id: str = "cust-demo-001"
    channel: str = "web"


class ChatResponse(BaseModel):
    session_id: str
    reply: str
    route: str
    reason: str
    blocked: bool
    trace_id: str
    span_id: str = ""                  # root span of the turn (feedback links to it)
    status: str = "completed"          # "completed" | "awaiting_confirmation"
    pending: dict | None = None        # transfer details the UI shows on the confirm card


_paused_traces: dict[str, trace.SpanContext] = {}   # session -> span context of the turn that is awaiting confirmation


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


async def _finish(session_id: str, req_customer: str, result: dict, root, span) -> ChatResponse:
    cfg = {"configurable": {"thread_id": session_id}}
    snap = await graph.aget_state(cfg)
    awaiting = "confirm" in (snap.next or ())
    reply = str(result["messages"][-1].content)
    span.set_attribute(SK.OUTPUT_VALUE, reply)
    tools_called, tool_calls = evidence.summary()
    span.set_attribute("sba.tools_called", tools_called)
    span.set_attribute("sba.tool_calls", tool_calls)
    span.set_attribute("sba.blocked", bool(result.get("blocked")))
    span.set_attribute("sba.span_role", "turn")  # stable, indexed marker: one per user turn; evaluator tasks filter on it
    span.set_attribute("router.route", result.get("route", ""))
    span.set_attribute("transfer.awaiting_confirmation", awaiting)
    root.set_attribute(SK.OUTPUT_VALUE, reply)
    if awaiting:
        _paused_traces[session_id] = root.get_span_context()
    return ChatResponse(session_id=session_id, reply=reply, route=result.get("route", ""), reason=result.get("reason", ""),
                        blocked=bool(result.get("blocked")), trace_id=format(span.get_span_context().trace_id, "032x"),
                        span_id=format(root.get_span_context().span_id, "016x"),
                        status="awaiting_confirmation" if awaiting else "completed",
                        pending=snap.values.get("pending") if awaiting else None)


def _stamp_root(message: str, extra: dict | None = None):
    """The FastAPI server span is the trace root. Arize's session view builds the conversation from the root
    span, so put the user message, session/user ids and (later) the reply on it too."""
    root = trace.get_current_span()
    root.set_attribute(SK.OPENINFERENCE_SPAN_KIND, Kind.CHAIN.value)
    root.set_attribute(SK.INPUT_VALUE, message)
    root.set_attribute(SK.INPUT_MIME_TYPE, "text/plain")
    root.set_attribute(SK.OUTPUT_MIME_TYPE, "text/plain")
    for key, value in get_attributes_from_context():
        root.set_attribute(key, value)
    for k, v in (extra or {}).items():
        root.set_attribute(k, v)
    if names := faults.active_names():  # lets you filter/compare healthy vs. degraded traffic in either tool
        root.set_attribute("demo.active_faults", ",".join(names))
        root.set_attribute("demo.scenario", faults.active_scenario or "custom")
    return root


@app.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest):
    session_id = req.session_id or f"sess-{uuid.uuid4().hex[:8]}"
    cfg = {"configurable": {"thread_id": session_id}}
    snap = await graph.aget_state(cfg)
    if "confirm" in (snap.next or ()):  # user typed something instead of confirming: treat as cancel, then continue
        await graph.aupdate_state(cfg, {"decision": "reject"}, as_node="transfer_agent")
        await graph.ainvoke(None, cfg)
    with using_attributes(session_id=session_id, user_id=req.customer_id, tags=["smartbankagent"],
                          metadata={"channel": req.channel, "app.version": "0.1.0"}):
        root = _stamp_root(req.message)
        evidence.begin()
        with node_span("smartbank.session_turn", Kind.AGENT, input_value=req.message) as span:
            result = await graph.ainvoke(
                {"messages": [HumanMessage(req.message)], "customer_id": req.customer_id, "blocked": False,
                 "pending": None, "decision": None, "executed": False},
                cfg,
            )
            return await _finish(session_id, req.customer_id, result, root, span)


@app.post("/chat/confirm", response_model=ChatResponse)
async def confirm(req: ConfirmRequest):
    """Human-in-the-loop step: approve or reject the transfer the graph is paused on."""
    cfg = {"configurable": {"thread_id": req.session_id}}
    snap = await graph.aget_state(cfg)
    if "confirm" not in (snap.next or ()):
        raise HTTPException(409, "nothing awaiting confirmation for this session")
    label = "Confirm transfer" if req.approve else "Cancel transfer"
    with using_attributes(session_id=req.session_id, user_id=req.customer_id, tags=["smartbankagent"],
                          metadata={"channel": req.channel, "app.version": "0.1.0", "hitl": "true"}):
        root = _stamp_root(label, {"hitl.decision": "approve" if req.approve else "reject"})
        evidence.begin()
        if (ctx := _paused_traces.pop(req.session_id, None)) is not None:
            root.add_link(ctx, {"link.type": "resumes"})  # connect to the turn that asked for confirmation
        with node_span("smartbank.session_turn", Kind.AGENT, input_value=label) as span:
            await graph.aupdate_state(cfg, {"decision": "approve" if req.approve else "reject"}, as_node="transfer_agent")
            result = await graph.ainvoke(None, cfg)
            return await _finish(req.session_id, req.customer_id, result, root, span)


class FeedbackRequest(BaseModel):
    session_id: str
    trace_id: str
    span_id: str
    label: str            # "up" | "down"
    comment: str | None = None


@app.post("/feedback")
async def feedback(req: FeedbackRequest):
    """Record user feedback as a span linked to the turn it rates (vendor-neutral; maps to an annotation downstream)."""
    if req.label not in ("up", "down"):
        raise HTTPException(422, "label must be 'up' or 'down'")
    target = trace.SpanContext(trace_id=int(req.trace_id, 16), span_id=int(req.span_id, 16), is_remote=True,
                               trace_flags=trace.TraceFlags(trace.TraceFlags.SAMPLED))
    with tracer.start_as_current_span("user_feedback", links=[trace.Link(target, {"link.type": "feedback_for"})]) as span:
        span.set_attribute(SK.OPENINFERENCE_SPAN_KIND, Kind.CHAIN.value)
        span.set_attribute(SK.SESSION_ID, req.session_id)
        span.set_attribute("feedback.label", req.label)
        span.set_attribute("feedback.score", 1 if req.label == "up" else 0)
        span.set_attribute("feedback.target_trace_id", req.trace_id)
        if req.comment:
            span.set_attribute("feedback.comment", req.comment)
    feedback_counter.add(1, {"label": req.label})
    return {"ok": True}
