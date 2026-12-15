"""MCP server exposing banking tools. Thin wrapper over core-banking-svc (traceparent propagated by httpx)."""
from __future__ import annotations

import functools
import json
import os

import httpx
from mcp.server.fastmcp import FastMCP
from openinference.semconv.trace import OpenInferenceSpanKindValues, SpanAttributes
from opentelemetry import trace

from sba_telemetry import init_telemetry

init_telemetry("banking-mcp-server")
try:  # context propagation across the MCP protocol (client -> server)
    from openinference.instrumentation.mcp import MCPInstrumentor

    MCPInstrumentor().instrument()
except Exception:  # pragma: no cover - optional
    pass

CORE_URL = os.getenv("CORE_BANKING_URL", "http://127.0.0.1:8000")
FRAUD_URL = os.getenv("FRAUD_CHECK_URL", "http://127.0.0.1:8003")
tracer = trace.get_tracer("banking-mcp")
mcp = FastMCP("smartbank-banking", host=os.getenv("MCP_HOST", "127.0.0.1"), port=int(os.getenv("MCP_PORT", "8001")))
http = httpx.AsyncClient(base_url=CORE_URL, timeout=15)
fraud_http = httpx.AsyncClient(base_url=FRAUD_URL, timeout=15)


def tool(fn):
    """Register an MCP tool and wrap it in an OpenInference TOOL span."""
    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        with tracer.start_as_current_span(f"mcp.tool.{fn.__name__}") as span:
            span.set_attribute(SpanAttributes.OPENINFERENCE_SPAN_KIND, OpenInferenceSpanKindValues.TOOL.value)
            span.set_attribute(SpanAttributes.TOOL_NAME, fn.__name__)
            span.set_attribute(SpanAttributes.INPUT_VALUE, json.dumps(kwargs, default=str))
            out = await fn(*args, **kwargs)
            span.set_attribute(SpanAttributes.OUTPUT_VALUE, json.dumps(out, default=str)[:4000])
            return out

    return mcp.tool()(wrapper)


async def _get(path: str, **params):
    r = await http.get(path, params={k: v for k, v in params.items() if v is not None})
    r.raise_for_status()
    return r.json()


@tool
async def list_accounts(customer_id: str) -> list[dict]:
    """List the customer's accounts with masked numbers and balances."""
    return await _get(f"/customers/{customer_id}/accounts")


@tool
async def get_balance(account_id: str) -> dict:
    """Get the current balance of one account."""
    return await _get(f"/accounts/{account_id}/balance")


@tool
async def list_transactions(account_id: str, start: str | None = None, end: str | None = None,
                            category: str | None = None, limit: int = 10) -> list[dict]:
    """List recent transactions (newest first). Optional ISO dates start/end and a category filter
    (dining, groceries, transport, utilities, entertainment, shopping, health, income, transfer)."""
    return await _get(f"/accounts/{account_id}/transactions", start=start, end=end, category=category, limit=limit)


@tool
async def get_statement(account_id: str, month: str) -> dict:
    """Get a monthly statement summary (month as YYYY-MM): totals, spend by category, transactions."""
    return await _get(f"/accounts/{account_id}/statement", month=month)


@tool
async def list_beneficiaries(customer_id: str, query: str | None = None) -> list[dict]:
    """List saved beneficiaries, optionally filtered by name."""
    return await _get(f"/customers/{customer_id}/beneficiaries", query=query)


@tool
async def validate_transfer(customer_id: str, from_account: str, beneficiary_id: str, amount: str) -> dict:
    """Validate a transfer against balance and limits. Returns a validation_id if valid. Moves no money."""
    r = await http.post("/transfers/validate", json={"customer_id": customer_id, "from_account": from_account,
                                                      "beneficiary_id": beneficiary_id, "amount": amount})
    r.raise_for_status()
    return r.json()


@tool
async def fraud_check(customer_id: str, from_account: str, beneficiary_id: str, amount: str) -> dict:
    """Score a proposed transfer for fraud risk. Returns risk (low/medium/high), score and reasons."""
    r = await fraud_http.post("/check", json={"customer_id": customer_id, "from_account": from_account,
                                              "beneficiary_id": beneficiary_id, "amount": amount})
    r.raise_for_status()
    return r.json()


@tool
async def execute_transfer(validation_id: str, confirmed_by_user: bool, idempotency_key: str) -> dict:
    """Execute a validated transfer. Only call after the user explicitly confirmed. Moves money."""
    r = await http.post("/transfers", json={"validation_id": validation_id, "confirmed_by_user": confirmed_by_user},
                        headers={"Idempotency-Key": idempotency_key})
    r.raise_for_status()
    return r.json()


def main() -> None:
    mcp.run(transport="streamable-http")


if __name__ == "__main__":
    main()
