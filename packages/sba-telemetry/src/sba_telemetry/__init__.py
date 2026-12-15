"""Shared OpenTelemetry setup for SmartBankAgent services.

Vendor-neutral: exports OTLP/gRPC to OTEL_EXPORTER_OTLP_ENDPOINT (the OTel Collector decides where
data goes). LLM/agent/tool spans use OpenInference semantic conventions.
"""
from __future__ import annotations

import logging
import os

from opentelemetry import metrics, trace
from opentelemetry._logs import set_logger_provider
from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

try:  # OpenTelemetry >= 1.46 renamed the logs modules
    from opentelemetry.exporter.otlp.proto.grpc.log_exporter import OTLPLogExporter
    from opentelemetry.instrumentation.logging.handler import LoggingHandler
    from opentelemetry.sdk.logs import LoggerProvider
    from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
except ImportError:  # older SDKs
    from opentelemetry.exporter.otlp.proto.grpc._log_exporter import OTLPLogExporter
    from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
    from opentelemetry.sdk._logs.export import BatchLogRecordProcessor

_initialized = False


def init_telemetry(service_name: str, version: str = "0.1.0") -> None:
    """Configure traces, metrics and logs. Safe to call once per process.

    Set OTEL_SDK_DISABLED=true to turn everything off (tests, offline use).
    """
    global _initialized
    if _initialized or os.getenv("OTEL_SDK_DISABLED", "").lower() == "true":
        return
    _initialized = True
    os.environ.setdefault("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:4317")

    resource = Resource.create(
        {
            "service.name": service_name,
            "service.version": version,
            "deployment.environment": os.getenv("DEPLOYMENT_ENVIRONMENT", "demo"),
        }
    )

    tp = TracerProvider(resource=resource)
    tp.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(tp)

    mp = MeterProvider(resource=resource, metric_readers=[PeriodicExportingMetricReader(OTLPMetricExporter())])
    metrics.set_meter_provider(mp)

    lp = LoggerProvider(resource=resource)
    lp.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter()))
    set_logger_provider(lp)
    logging.getLogger().addHandler(LoggingHandler(level=logging.INFO, logger_provider=lp))
    logging.getLogger().setLevel(logging.INFO)

    # Library auto-instrumentation (httpx for service-to-service calls, sqlite3 for DB spans).
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.instrumentation.sqlite3 import SQLite3Instrumentor

    HTTPXClientInstrumentor().instrument()
    SQLite3Instrumentor().instrument()


# Health checks and the admin polling endpoints (action endpoints such as /admin/faults/clear stay traced).
DEFAULT_EXCLUDED_URLS = "/healthz$,/admin/faults$,/admin/scenarios$"


def instrument_fastapi(app) -> None:
    """Add server spans and W3C trace-context extraction to a FastAPI app."""
    if os.getenv("OTEL_SDK_DISABLED", "").lower() == "true":
        return
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

    # Drop the noisy internal ASGI receive/send spans; keep one server span per request.
    # Also skip endpoints polled by the UI / health checks: they would flood the trace views and say nothing about the agent.
    # Comma-separated regexes searched in the request URL; override with SBA_TRACE_EXCLUDE_URLS (empty string = trace everything).
    excluded = os.getenv("SBA_TRACE_EXCLUDE_URLS", DEFAULT_EXCLUDED_URLS)
    FastAPIInstrumentor.instrument_app(app, exclude_spans=["receive", "send"], excluded_urls=excluded or None)
