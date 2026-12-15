"""Emit one synthetic multi-agent banking trace using OpenInference semantic conventions.

Plain OpenTelemetry SDK + `openinference-semantic-conventions`; no vendor SDK. The trace mimics the
planned SmartBankAgent shape:

  AGENT smartbank.session_turn
  ├─ GUARDRAIL input_guard
  ├─ AGENT supervisor ── LLM route_decision
  ├─ AGENT transfer_agent ── LLM plan, TOOL list_beneficiaries, AGENT fraud_risk_agent ── TOOL fraud_check
  └─ GUARDRAIL output_guard

Usage:
  python scripts/hello_trace.py            # sends OTLP/gRPC to OTEL_EXPORTER_OTLP_ENDPOINT (default localhost:4317)
  python scripts/hello_trace.py --console  # prints spans locally, no collector needed
"""
import argparse
import json
import os
import time
import uuid

from openinference.semconv.trace import (
    OpenInferenceMimeTypeValues,
    OpenInferenceSpanKindValues,
    SpanAttributes,
    ToolCallAttributes,
)
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter, SimpleSpanProcessor

SK = SpanAttributes
KIND = OpenInferenceSpanKindValues


def setup(console: bool) -> trace.Tracer:
    resource = Resource.create(
        {
            "service.name": os.getenv("OTEL_SERVICE_NAME", "smartbankagent-hello"),
            "service.version": "0.1.0",
            "deployment.environment": "demo",
        }
    )
    provider = TracerProvider(resource=resource)
    if console:
        provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
    else:
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter

        endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:4317")
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, insecure=True)))
    trace.set_tracer_provider(provider)
    return trace.get_tracer("smartbankagent.hello")


def span(tracer, name, kind, *, inp=None, out=None, **attrs):
    """Start a span with OpenInference attributes. Returns a context manager."""
    s = tracer.start_as_current_span(name)
    return _Span(s, kind, inp, out, attrs)


class _Span:
    def __init__(self, cm, kind, inp, out, attrs):
        self.cm, self.kind, self.inp, self.out, self.attrs = cm, kind, inp, out, attrs

    def __enter__(self):
        sp = self.cm.__enter__()
        sp.set_attribute(SK.OPENINFERENCE_SPAN_KIND, self.kind.value)
        if self.inp is not None:
            sp.set_attribute(SK.INPUT_VALUE, self.inp)
        for k, v in self.attrs.items():
            sp.set_attribute(k, v)
        if self.out is not None:
            sp.set_attribute(SK.OUTPUT_VALUE, self.out)
        return sp

    def __exit__(self, *a):
        return self.cm.__exit__(*a)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--console", action="store_true", help="print spans instead of sending OTLP")
    args = ap.parse_args()
    tracer = setup(args.console)

    session_id = f"sess-{uuid.uuid4().hex[:8]}"
    common = {SK.SESSION_ID: session_id, SK.USER_ID: "cust-demo-001"}
    user_msg = "Transfer 5000 to Ravi"

    with span(tracer, "smartbank.session_turn", KIND.AGENT, inp=user_msg, **common, **{"agent.name": "smartbank"}):
        with span(tracer, "input_guard", KIND.GUARDRAIL, inp=user_msg, out="pass", **common):
            time.sleep(0.01)

        with span(tracer, "supervisor", KIND.AGENT, inp=user_msg, **common, **{"agent.name": "supervisor"}):
            with span(
                tracer,
                "route_decision",
                KIND.LLM,
                inp=user_msg,
                out=json.dumps({"route": "transfer", "confidence": 0.93}),
                **common,
                **{
                    SK.LLM_MODEL_NAME: "mock-router-1",
                    SK.LLM_PROVIDER: "mock",
                    SK.LLM_TOKEN_COUNT_PROMPT: 120,
                    SK.LLM_TOKEN_COUNT_COMPLETION: 18,
                    SK.LLM_TOKEN_COUNT_TOTAL: 138,
                    SK.OUTPUT_MIME_TYPE: OpenInferenceMimeTypeValues.JSON.value,
                },
            ):
                time.sleep(0.05)

        with span(tracer, "transfer_agent", KIND.AGENT, inp=user_msg, **common, **{"agent.name": "transfer_agent"}):
            with span(
                tracer,
                "plan",
                KIND.LLM,
                inp=user_msg,
                out="Resolve beneficiary Ravi, validate, request confirmation.",
                **common,
                **{
                    SK.LLM_MODEL_NAME: "mock-planner-1",
                    SK.LLM_PROVIDER: "mock",
                    SK.LLM_TOKEN_COUNT_PROMPT: 300,
                    SK.LLM_TOKEN_COUNT_COMPLETION: 40,
                    SK.LLM_TOKEN_COUNT_TOTAL: 340,
                },
            ):
                time.sleep(0.08)
            with span(
                tracer,
                "list_beneficiaries",
                KIND.TOOL,
                inp=json.dumps({"query": "Ravi"}),
                out=json.dumps([{"id": "ben-17", "name": "Ravi K"}]),
                **common,
                **{SK.TOOL_NAME: "list_beneficiaries", SK.TOOL_DESCRIPTION: "Find saved beneficiaries"},
            ):
                time.sleep(0.04)
            with span(tracer, "fraud_risk_agent", KIND.AGENT, **common, **{"agent.name": "fraud_risk_agent"}):
                with span(
                    tracer,
                    "fraud_check",
                    KIND.TOOL,
                    inp=json.dumps({"amount": 5000, "beneficiary": "ben-17"}),
                    out=json.dumps({"risk": "low"}),
                    **common,
                    **{SK.TOOL_NAME: "fraud_check"},
                ):
                    time.sleep(0.03)

        with span(
            tracer,
            "output_guard",
            KIND.GUARDRAIL,
            inp="Please confirm transfer of INR 5,000 to Ravi K.",
            out="pass",
            **common,
        ):
            time.sleep(0.01)

    trace.get_tracer_provider().shutdown()  # flush
    print(f"Sent hello trace. session.id={session_id}")


if __name__ == "__main__":
    main()
