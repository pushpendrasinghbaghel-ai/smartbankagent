from __future__ import annotations

import argparse
import asyncio

from .personas import PERSONAS
from .runner import run


def main() -> None:
    ap = argparse.ArgumentParser(prog="sba-loadgen", description="SmartBankAgent synthetic traffic")
    ap.add_argument("--url", default="http://127.0.0.1:8002", help="agent-api base URL")
    ap.add_argument("--users", type=int, default=3, help="concurrent virtual users")
    ap.add_argument("--duration", type=float, default=120, help="seconds to generate traffic (journeys in flight finish)")
    ap.add_argument("--think", default="1,4", help="min,max think time in seconds between messages")
    ap.add_argument("--script", default="", help="fault timeline, e.g. 'slow_llm@60,clear@180' (names from /admin/scenarios, 'clear', 'reset')")
    ap.add_argument("--mix", default="", help="persona weights, e.g. 'transferor=60,balance_checker=40' (default: built-in mix)")
    ap.add_argument("--reset", action="store_true", help="reset demo data before starting")
    ap.add_argument("--reset-every", type=float, default=0, help="seconds between demo-data top-ups (keeps active faults); 0 = off")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--channel", default="loadgen", help="value of the 'channel' metadata attribute on every trace")
    ap.add_argument("--list", action="store_true", help="list personas and exit")
    a = ap.parse_args()

    if a.list:
        for name, (w, _) in PERSONAS.items():
            print(f"{name:<18} weight {w}")
        return
    mix = {n: w for n, (w, _) in PERSONAS.items()}
    if a.mix:
        mix = {}
        for part in a.mix.split(","):
            n, _, w = part.partition("=")
            if n not in PERSONAS:
                raise SystemExit(f"unknown persona {n!r}; use --list")
            mix[n] = int(w or 1)
    lo, hi = (float(x) for x in a.think.split(","))
    print(f"Load: {a.users} users for {a.duration:.0f}s against {a.url}; personas {mix}; script '{a.script or '-'}'", flush=True)
    stats = asyncio.run(run(a.url, a.users, a.duration, (lo, hi), a.script, mix, a.seed, a.reset, a.channel, a.reset_every))
    print(stats.report())
