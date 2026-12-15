"""Rules-based fraud/risk scoring (synthetic). Calls core-banking to look up beneficiary age."""
from __future__ import annotations

import logging
import os
import random
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from decimal import Decimal

import httpx
from fastapi import FastAPI, HTTPException
from opentelemetry import metrics, trace
from pydantic import BaseModel, Field

from sba_telemetry import init_telemetry, instrument_fastapi

init_telemetry("fraud-check-svc")
log = logging.getLogger("fraud-check")
tracer = trace.get_tracer("fraud-check")
checks = metrics.get_meter("fraud-check").create_counter("sba.fraud.checks", description="Risk checks by result")

CORE_URL = os.getenv("CORE_BANKING_URL", "http://127.0.0.1:8000")
http = httpx.Client(base_url=CORE_URL, timeout=10)
recent: dict[str, deque] = defaultdict(lambda: deque(maxlen=20))  # customer -> timestamps of checks

app = FastAPI(title="fraud-check-svc", version="0.1.0")
instrument_fastapi(app)
faults = {"latency_ms": int(os.getenv("FAULT_LATENCY_MS", "0")), "error_rate": float(os.getenv("FAULT_ERROR_RATE", "0"))}


class FaultConfig(BaseModel):
    latency_ms: int = Field(0, ge=0, le=30_000)
    error_rate: float = Field(0.0, ge=0, le=1)


@app.post("/admin/faults")
def set_faults(cfg: FaultConfig):
    faults.update(cfg.model_dump())
    log.warning("fault injection updated: %s", faults)
    return faults


@app.post("/admin/reset")
def reset():
    recent.clear()
    faults.update(latency_ms=0, error_rate=0.0)
    return {"status": "reset"}


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


class CheckRequest(BaseModel):
    customer_id: str
    from_account: str
    beneficiary_id: str
    amount: Decimal = Field(gt=0)


@app.post("/check")
def check(req: CheckRequest):
    if faults["latency_ms"]:
        time.sleep(faults["latency_ms"] / 1000)
    if faults["error_rate"] and random.random() < faults["error_rate"]:
        checks.add(1, {"result": "error"})
        raise HTTPException(503, "fraud engine unavailable (injected fault)")

    score, reasons = 0, []
    if req.amount >= 100_000:
        score += 40; reasons.append("amount >= INR 100,000")
    elif req.amount >= 50_000:
        score += 20; reasons.append("amount >= INR 50,000")

    with tracer.start_as_current_span("fraud.lookup_beneficiary"):
        r = http.get(f"/customers/{req.customer_id}/beneficiaries")
        r.raise_for_status()
        ben = next((b for b in r.json() if b["id"] == req.beneficiary_id), None)
    if ben is None:
        score += 50; reasons.append("unknown beneficiary")
    else:
        age = (datetime.now(timezone.utc).date() - datetime.fromisoformat(ben["added_at"]).date()).days
        if age < 3:
            score += 25; reasons.append(f"new beneficiary ({age} days old)")

    now = time.time()
    q = recent[req.customer_id]
    q.append(now)
    if sum(1 for t in q if now - t < 600) >= 4:
        score += 30; reasons.append("high velocity: 4+ transfer checks in 10 minutes")

    risk = "low" if score < 30 else "medium" if score < 60 else "high"
    checks.add(1, {"result": risk})
    trace.get_current_span().set_attribute("fraud.score", score)
    trace.get_current_span().set_attribute("fraud.risk", risk)
    return {"risk": risk, "score": score, "reasons": reasons or ["no risk indicators"]}
