"""SQLite storage + deterministic synthetic seed data. All data is fake."""
from __future__ import annotations

import os
import random
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

DB_PATH = os.getenv("SBA_DB_PATH", str(Path(__file__).resolve().parents[1] / "data" / "core_banking.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (id TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS accounts (
  id TEXT PRIMARY KEY, customer_id TEXT NOT NULL, type TEXT NOT NULL, currency TEXT NOT NULL DEFAULT 'INR',
  number_masked TEXT NOT NULL, balance_minor INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS transactions (
  id TEXT PRIMARY KEY, account_id TEXT NOT NULL, ts TEXT NOT NULL, description TEXT NOT NULL,
  category TEXT NOT NULL, direction TEXT NOT NULL CHECK (direction IN ('debit','credit')),
  amount_minor INTEGER NOT NULL, balance_after_minor INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS ix_txn_acc_ts ON transactions(account_id, ts);
CREATE TABLE IF NOT EXISTS beneficiaries (
  id TEXT PRIMARY KEY, customer_id TEXT NOT NULL, name TEXT NOT NULL, bank TEXT NOT NULL,
  account_masked TEXT NOT NULL, added_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS validations (
  id TEXT PRIMARY KEY, customer_id TEXT NOT NULL, from_account TEXT NOT NULL, beneficiary_id TEXT NOT NULL,
  amount_minor INTEGER NOT NULL, expires_at TEXT NOT NULL, used INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS transfers (
  id TEXT PRIMARY KEY, idempotency_key TEXT UNIQUE NOT NULL, customer_id TEXT NOT NULL, from_account TEXT NOT NULL,
  beneficiary_id TEXT NOT NULL, amount_minor INTEGER NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL,
  reference TEXT NOT NULL);
"""

CATEGORIES = {
    "Swiggy": "dining", "Zomato": "dining", "Cafe Coffee Day": "dining", "Big Bazaar": "groceries",
    "BigBasket": "groceries", "Uber": "transport", "Metro Card Recharge": "transport",
    "Airtel Postpaid": "utilities", "BESCOM Electricity": "utilities", "Netflix": "entertainment",
    "Amazon": "shopping", "Myntra": "shopping", "Apollo Pharmacy": "health",
}


def connect() -> sqlite3.Connection:
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    if conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 0:
        seed(conn)


def seed(conn: sqlite3.Connection, today: date | None = None) -> None:
    rng = random.Random(42)
    today = today or datetime.now(timezone.utc).date()
    conn.execute("INSERT INTO customers VALUES ('cust-demo-001', 'Asha Verma')")
    conn.execute("INSERT INTO customers VALUES ('cust-demo-002', 'Rohan Mehta')")
    accounts = [
        ("acc-1001", "cust-demo-001", "savings", "XXXXXX4821", 18_450_000),
        ("acc-1002", "cust-demo-001", "current", "XXXXXX7310", 6_200_000),
        ("acc-2001", "cust-demo-002", "savings", "XXXXXX9054", 9_900_000),
    ]
    for acc in accounts:
        conn.execute("INSERT INTO accounts (id,customer_id,type,number_masked,balance_minor) VALUES (?,?,?,?,?)", acc)

    for ben in [
        ("ben-17", "cust-demo-001", "Ravi Kumar", "Demo Bank", "XXXXXX1177"),
        ("ben-18", "cust-demo-001", "Meera Shah", "Demo Bank", "XXXXXX2288"),
        ("ben-19", "cust-demo-001", "Landlord - S. Iyer", "Other Demo Bank", "XXXXXX3399"),
        ("ben-20", "cust-demo-002", "Asha Verma", "Demo Bank", "XXXXXX4821"),
    ]:
        conn.execute("INSERT INTO beneficiaries VALUES (?,?,?,?,?,?)", (*ben, (today - timedelta(days=200)).isoformat()))

    # ~120 days of history per account, generated backwards from the current balance.
    merchants = list(CATEGORIES)
    for acc_id, _, _, _, balance in accounts:
        bal = balance
        rows = []
        for d in range(0, 120):
            day = today - timedelta(days=d)
            for _ in range(rng.choice([0, 1, 1, 2])):
                ts = datetime(day.year, day.month, day.day, rng.randint(7, 22), rng.randint(0, 59), tzinfo=timezone.utc)
                if day.day == 1 and rng.random() < 0.9:
                    desc, cat, direction, amt = "Salary - Demo Corp", "income", "credit", rng.randint(9_000_000, 9_500_000)
                else:
                    m = rng.choice(merchants)
                    desc, cat, direction, amt = m, CATEGORIES[m], "debit", rng.randint(15_000, 650_000)
                rows.append((ts.isoformat(), desc, cat, direction, amt))
        rows.sort(reverse=True)  # newest first; walk back to compute running balance
        for i, (ts, desc, cat, direction, amt) in enumerate(rows):
            conn.execute(
                "INSERT INTO transactions VALUES (?,?,?,?,?,?,?,?)",
                (f"txn-{acc_id}-{i:04d}", acc_id, ts, desc, cat, direction, amt, bal),
            )
            bal = bal - amt if direction == "credit" else bal + amt
