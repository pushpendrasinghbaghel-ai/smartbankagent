"""Synthetic core banking service. FAKE data, NOT a real bank."""
from __future__ import annotations

import logging
import os
import random
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from fastapi import FastAPI, Header, HTTPException, Query
from opentelemetry import metrics, trace
from pydantic import BaseModel, Field

from sba_telemetry import init_telemetry, instrument_fastapi

from . import db

init_telemetry("core-banking-svc")
log = logging.getLogger("core-banking")
tracer = trace.get_tracer("core-banking")
meter = metrics.get_meter("core-banking")
transfers_counter = meter.create_counter("sba.transfers", description="Transfers by outcome")

PER_TXN_LIMIT_MINOR = 20_000_000    # INR 200,000
DAILY_LIMIT_MINOR = 50_000_000      # INR 500,000

app = FastAPI(title="core-banking-svc", version="0.1.0")
conn = db.connect()
db.init_db(conn)
instrument_fastapi(app)

# --- fault injection (demo scenarios) -------------------------------------------------------
faults = {"db_latency_ms": int(os.getenv("FAULT_DB_LATENCY_MS", "0")), "error_rate": float(os.getenv("FAULT_ERROR_RATE", "0"))}


class FaultConfig(BaseModel):
    db_latency_ms: int = Field(0, ge=0, le=30_000)
    error_rate: float = Field(0.0, ge=0, le=1)


@app.post("/admin/faults")
def set_faults(cfg: FaultConfig):
    faults.update(cfg.model_dump())
    log.warning("fault injection updated: %s", faults)
    return faults


@app.get("/admin/faults")
def get_faults():
    return faults


@app.post("/admin/reset")
def reset_demo_data():
    """Wipe and re-seed all demo data (balances, history, beneficiaries) and clear injected faults."""
    for table in ("transfers", "validations", "transactions", "beneficiaries", "accounts", "customers"):
        conn.execute(f"DELETE FROM {table}")
    db.seed(conn)
    faults.update(db_latency_ms=0, error_rate=0.0)
    log.warning("demo data reset")
    return {"status": "reset"}


def q(sql: str, params: tuple = ()):
    """Run a read query, applying injected latency/errors inside its own span."""
    with tracer.start_as_current_span("core_banking.query") as span:
        if faults["db_latency_ms"]:
            span.set_attribute("fault.injected_latency_ms", faults["db_latency_ms"])
            time.sleep(faults["db_latency_ms"] / 1000)
        if faults["error_rate"] and random.random() < faults["error_rate"]:
            span.set_attribute("fault.injected_error", True)
            log.error("injected database error")
            raise HTTPException(500, "database unavailable (injected fault)")
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def money(minor: int) -> str:
    return str((Decimal(minor) / 100).quantize(Decimal("0.01")))


def txn_out(r: dict) -> dict:
    return {
        "id": r["id"], "ts": r["ts"], "description": r["description"], "category": r["category"],
        "direction": r["direction"], "amount": money(r["amount_minor"]),
        "balance_after": money(r["balance_after_minor"]),
    }


def get_account(account_id: str) -> dict:
    rows = q("SELECT * FROM accounts WHERE id=?", (account_id,))
    if not rows:
        raise HTTPException(404, f"account {account_id} not found")
    return rows[0]


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.get("/customers/{customer_id}/accounts")
def list_accounts(customer_id: str):
    rows = q("SELECT * FROM accounts WHERE customer_id=?", (customer_id,))
    if not rows:
        raise HTTPException(404, "customer not found or has no accounts")
    return [{"id": r["id"], "type": r["type"], "currency": r["currency"], "number_masked": r["number_masked"],
             "balance": money(r["balance_minor"])} for r in rows]


@app.get("/accounts/{account_id}/balance")
def balance(account_id: str):
    a = get_account(account_id)
    return {"account_id": a["id"], "currency": a["currency"], "balance": money(a["balance_minor"])}


@app.get("/accounts/{account_id}/transactions")
def transactions(account_id: str, start: date | None = None, end: date | None = None,
                 category: str | None = None, limit: int = Query(10, ge=1, le=200)):
    get_account(account_id)
    sql, params = "SELECT * FROM transactions WHERE account_id=?", [account_id]
    if start:
        sql += " AND ts >= ?"; params.append(start.isoformat())
    if end:
        sql += " AND ts < ?"; params.append((end + timedelta(days=1)).isoformat())
    if category:
        sql += " AND category=?"; params.append(category)
    sql += " ORDER BY ts DESC LIMIT ?"; params.append(limit)
    return [txn_out(r) for r in q(sql, tuple(params))]


@app.get("/accounts/{account_id}/statement")
def statement(account_id: str, month: str = Query(..., pattern=r"^\d{4}-\d{2}$")):
    a = get_account(account_id)
    y, m = map(int, month.split("-"))
    if not 1 <= m <= 12:
        raise HTTPException(422, "invalid month")
    start = date(y, m, 1)
    end = date(y + (m == 12), (m % 12) + 1, 1)
    rows = q("SELECT * FROM transactions WHERE account_id=? AND ts>=? AND ts<? ORDER BY ts",
             (account_id, start.isoformat(), end.isoformat()))
    credits = sum(r["amount_minor"] for r in rows if r["direction"] == "credit")
    debits = sum(r["amount_minor"] for r in rows if r["direction"] == "debit")
    by_cat: dict[str, int] = {}
    for r in rows:
        if r["direction"] == "debit":
            by_cat[r["category"]] = by_cat.get(r["category"], 0) + r["amount_minor"]
    return {
        "account_id": a["id"], "month": month, "currency": a["currency"],
        "total_credits": money(credits), "total_debits": money(debits), "transaction_count": len(rows),
        "spend_by_category": {k: money(v) for k, v in sorted(by_cat.items(), key=lambda kv: -kv[1])},
        "transactions": [txn_out(r) for r in rows],
    }


@app.get("/customers/{customer_id}/beneficiaries")
def beneficiaries(customer_id: str, query: str | None = None):
    rows = q("SELECT * FROM beneficiaries WHERE customer_id=?", (customer_id,))
    if query:
        rows = [r for r in rows if query.lower() in r["name"].lower()]
    return [{"id": r["id"], "name": r["name"], "bank": r["bank"], "account_masked": r["account_masked"],
             "added_at": r["added_at"]} for r in rows]


# --- transfers ------------------------------------------------------------------------------
class TransferRequest(BaseModel):
    customer_id: str
    from_account: str
    beneficiary_id: str
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)


def evaluate_transfer(req: TransferRequest) -> tuple[list[str], dict]:
    reasons: list[str] = []
    accs = q("SELECT * FROM accounts WHERE id=? AND customer_id=?", (req.from_account, req.customer_id))
    bens = q("SELECT * FROM beneficiaries WHERE id=? AND customer_id=?", (req.beneficiary_id, req.customer_id))
    amount_minor = int(req.amount * 100)
    if not accs:
        reasons.append("source account not found for this customer")
    if not bens:
        reasons.append("beneficiary not found for this customer")
    if accs and accs[0]["balance_minor"] < amount_minor:
        reasons.append("insufficient balance")
    if amount_minor > PER_TXN_LIMIT_MINOR:
        reasons.append(f"exceeds per-transaction limit of INR {money(PER_TXN_LIMIT_MINOR)}")
    if accs:
        day_start = datetime.now(timezone.utc).date().isoformat()
        used = q("SELECT COALESCE(SUM(amount_minor),0) AS s FROM transfers WHERE from_account=? AND created_at>=? AND status='completed'",
                 (req.from_account, day_start))[0]["s"]
        if used + amount_minor > DAILY_LIMIT_MINOR:
            reasons.append(f"exceeds daily limit of INR {money(DAILY_LIMIT_MINOR)}")
    return reasons, {"account": accs[0] if accs else None, "beneficiary": bens[0] if bens else None, "amount_minor": amount_minor}


@app.post("/transfers/validate")
def validate_transfer(req: TransferRequest):
    reasons, ctx = evaluate_transfer(req)
    out = {"valid": not reasons, "reasons": reasons, "validation_id": None, "expires_in_seconds": 0}
    if not reasons:
        vid = f"val-{uuid.uuid4().hex[:12]}"
        exp = datetime.now(timezone.utc) + timedelta(minutes=10)
        conn.execute("INSERT INTO validations (id,customer_id,from_account,beneficiary_id,amount_minor,expires_at) VALUES (?,?,?,?,?,?)",
                     (vid, req.customer_id, req.from_account, req.beneficiary_id, ctx["amount_minor"], exp.isoformat()))
        out.update(validation_id=vid, expires_in_seconds=600, beneficiary_name=ctx["beneficiary"]["name"],
                   amount=money(ctx["amount_minor"]), currency="INR")
    return out


class ExecuteRequest(BaseModel):
    validation_id: str
    confirmed_by_user: bool


@app.post("/transfers")
def execute_transfer(req: ExecuteRequest, idempotency_key: str = Header(..., alias="Idempotency-Key")):
    """Execute a previously validated transfer. Requires explicit user confirmation + idempotency key."""
    prior = q("SELECT * FROM transfers WHERE idempotency_key=?", (idempotency_key,))
    if prior:
        p = prior[0]
        return {"transfer_id": p["id"], "status": p["status"], "reference": p["reference"], "amount": money(p["amount_minor"]),
                "idempotent_replay": True}
    if not req.confirmed_by_user:
        transfers_counter.add(1, {"outcome": "rejected_unconfirmed"})
        raise HTTPException(409, "transfer requires explicit user confirmation")
    vals = q("SELECT * FROM validations WHERE id=?", (req.validation_id,))
    if not vals or vals[0]["used"] or datetime.fromisoformat(vals[0]["expires_at"]) < datetime.now(timezone.utc):
        transfers_counter.add(1, {"outcome": "rejected_invalid_validation"})
        raise HTTPException(409, "validation missing, used or expired; validate again")
    v = vals[0]
    with tracer.start_as_current_span("core_banking.post_transfer"):
        cur = conn.execute("UPDATE accounts SET balance_minor = balance_minor - ? WHERE id=? AND balance_minor >= ?",
                           (v["amount_minor"], v["from_account"], v["amount_minor"]))
        if cur.rowcount == 0:
            transfers_counter.add(1, {"outcome": "failed_insufficient"})
            raise HTTPException(409, "insufficient balance at execution time")
        conn.execute("UPDATE validations SET used=1 WHERE id=?", (req.validation_id,))
        tid, ref = f"trf-{uuid.uuid4().hex[:10]}", f"REF{random.randint(10**9, 10**10 - 1)}"
        now = datetime.now(timezone.utc).isoformat()
        conn.execute("INSERT INTO transfers VALUES (?,?,?,?,?,?,?,?,?)",
                     (tid, idempotency_key, v["customer_id"], v["from_account"], v["beneficiary_id"], v["amount_minor"],
                      "completed", now, ref))
        new_bal = q("SELECT balance_minor FROM accounts WHERE id=?", (v["from_account"],))[0]["balance_minor"]
        conn.execute("INSERT INTO transactions VALUES (?,?,?,?,?,?,?,?)",
                     (f"txn-{tid}", v["from_account"], now, f"Transfer to {v['beneficiary_id']} ({ref})", "transfer",
                      "debit", v["amount_minor"], new_bal))
    transfers_counter.add(1, {"outcome": "completed"})
    log.info("transfer completed", extra={"transfer_id": tid, "amount_minor": v["amount_minor"]})
    return {"transfer_id": tid, "status": "completed", "reference": ref, "amount": money(v["amount_minor"]),
            "idempotent_replay": False}
