import os
import tempfile

os.environ["OTEL_SDK_DISABLED"] = "true"
os.environ["SBA_DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t.db")

from fastapi.testclient import TestClient  # noqa: E402

from core_banking.main import app  # noqa: E402

c = TestClient(app)
CUST = "cust-demo-001"


def test_accounts_and_balance():
    accs = c.get(f"/customers/{CUST}/accounts").json()
    assert {a["id"] for a in accs} == {"acc-1001", "acc-1002"}
    assert c.get("/accounts/acc-1001/balance").json()["balance"] == "184500.00"


def test_transactions_newest_first_and_filter():
    t = c.get("/accounts/acc-1001/transactions?limit=5").json()
    assert len(t) == 5 and t[0]["ts"] >= t[-1]["ts"]
    d = c.get("/accounts/acc-1001/transactions?category=dining&limit=50").json()
    assert d and all(x["category"] == "dining" for x in d)


def test_statement_totals_consistent():
    from datetime import date
    today = date.today()
    s = c.get(f"/accounts/acc-1001/statement?month={today.year}-{today.month:02d}").json()
    assert s["transaction_count"] == len(s["transactions"])


def test_transfer_requires_validation_confirmation_and_is_idempotent():
    body = {"customer_id": CUST, "from_account": "acc-1001", "beneficiary_id": "ben-17", "amount": "5000.00"}
    v = c.post("/transfers/validate", json=body).json()
    assert v["valid"] and v["validation_id"]
    # not confirmed -> rejected
    r = c.post("/transfers", json={"validation_id": v["validation_id"], "confirmed_by_user": False}, headers={"Idempotency-Key": "k0"})
    assert r.status_code == 409
    r1 = c.post("/transfers", json={"validation_id": v["validation_id"], "confirmed_by_user": True}, headers={"Idempotency-Key": "k1"})
    assert r1.status_code == 200 and r1.json()["status"] == "completed"
    r2 = c.post("/transfers", json={"validation_id": v["validation_id"], "confirmed_by_user": True}, headers={"Idempotency-Key": "k1"})
    assert r2.json()["idempotent_replay"] and r2.json()["transfer_id"] == r1.json()["transfer_id"]
    # validation is single use
    r3 = c.post("/transfers", json={"validation_id": v["validation_id"], "confirmed_by_user": True}, headers={"Idempotency-Key": "k2"})
    assert r3.status_code == 409
    assert c.get("/accounts/acc-1001/balance").json()["balance"] == "179500.00"


def test_validation_rules():
    base = {"customer_id": CUST, "from_account": "acc-1001", "beneficiary_id": "ben-17"}
    assert not c.post("/transfers/validate", json={**base, "amount": "9999999.00"}).json()["valid"]
    # someone else's beneficiary
    assert not c.post("/transfers/validate", json={**base, "beneficiary_id": "ben-20", "amount": "10"}).json()["valid"]


def test_fault_injection_error():
    c.post("/admin/faults", json={"error_rate": 1.0})
    assert c.get("/accounts/acc-1001/balance").status_code == 500
    c.post("/admin/faults", json={"error_rate": 0})
    assert c.get("/accounts/acc-1001/balance").status_code == 200
