"""Small helpers to create OpenInference-typed spans around graph nodes."""
from __future__ import annotations

from contextlib import contextmanager

from openinference.instrumentation import get_attributes_from_context
from openinference.semconv.trace import OpenInferenceSpanKindValues, SpanAttributes
from opentelemetry import trace

tracer = trace.get_tracer("smartbankagent.agent-api")
SK = SpanAttributes


@contextmanager
def node_span(name: str, kind: OpenInferenceSpanKindValues, *, parent: str | None = None, input_value: str | None = None):
    """Span for a graph node. graph.node.* attributes let Arize draw the agent graph."""
    with tracer.start_as_current_span(name) as span:
        span.set_attribute(SK.OPENINFERENCE_SPAN_KIND, kind.value)
        # session.id / user.id / metadata / tags from using_attributes() are applied to instrumentor spans only;
        # copy them onto our own spans so Arize can group the conversation (session view reads the root span).
        for key, value in get_attributes_from_context():
            span.set_attribute(key, value)
        span.set_attribute(SK.INPUT_MIME_TYPE, "text/plain")
        span.set_attribute(SK.OUTPUT_MIME_TYPE, "text/plain")
        span.set_attribute("graph.node.id", name)
        if parent:
            span.set_attribute("graph.node.parent_id", parent)
        if kind == OpenInferenceSpanKindValues.AGENT:
            span.set_attribute("agent.name", name)
        if input_value is not None:
            span.set_attribute(SK.INPUT_VALUE, input_value)
        yield span
