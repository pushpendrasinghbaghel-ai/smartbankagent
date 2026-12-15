"""Activate each demo scenario, send its suggested message, and report what a user would experience.

Usage: python scripts/fault_smoke.py [--url http://127.0.0.1:8002] [--only slow_llm,db_errors]
Resets demo data first and clears all faults at the end.
"""
import argparse
import json
import time
import urllib.error
import urllib.request
import uuid


def call(url: str, path: str, body: dict | None = None, method: str = "POST") -> dict:
    data = json.dumps(body).encode() if body is not None else (b"" if method == "POST" else None)
    req = urllib.request.Request(url + path, data=data, method=method, headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        return {"http_error": e.code, "body": e.read().decode()[:200]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8002")
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    only = set(filter(None, a.only.split(",")))

    print("reset:", call(a.url, "/admin/reset-demo").get("status"))
    base = time.time(); call(a.url, "/chat", {"message": "What is my balance?", "session_id": "warm"}); warm = time.time() - base
    print(f"baseline latency (no faults): {warm:.1f}s\n")
    for s in call(a.url, "/admin/scenarios", method="GET")["scenarios"]:
        if only and s["id"] not in only:
            continue
        call(a.url, f"/admin/scenarios/{s['id']}/activate")
        t0 = time.time()
        d = call(a.url, "/chat", {"message": s["try"], "session_id": f"sess-{uuid.uuid4().hex[:8]}"})
        dt = time.time() - t0
        if "http_error" in d:
            out = f"HTTP {d['http_error']} {d['body']}"
        else:
            out = f"route={d['route']} status={d['status']} | {d['reply'][:130]}"
        print(f"[{s['id']}] {dt:5.1f}s  {out}")
    print("\nclear:", list(call(a.url, "/admin/faults/clear")["agent"].values()))
    print("reset:", call(a.url, "/admin/reset-demo").get("status"))


if __name__ == "__main__":
    main()
