from __future__ import annotations

import asyncio
import random
import re
import time
import uuid

import httpx

from .personas import PERSONAS, Ctx
from .stats import Stats

CUSTOMERS = ["cust-demo-001", "cust-demo-002"]


class Api:
    def __init__(self, base: str, stats: Stats, channel: str = "loadgen"):
        self.http = httpx.AsyncClient(base_url=base, timeout=180, headers={"user-agent": "smartbankagent-loadgen/0.1"})
        self.stats, self.channel = stats, channel

    async def post(self, persona: str, path: str, body: dict) -> dict:
        t0 = time.time()
        try:
            r = await self.http.post(path, json=body)
            r.raise_for_status()
            d = r.json()
            outcome = "blocked" if d.get("blocked") else d.get("status")
            self.stats.turn(persona, time.time() - t0, True, outcome, d.get("route"))
            return d
        except Exception:  # noqa: BLE001 - count and carry on; a load test must not stop on one failure
            self.stats.turn(persona, time.time() - t0, False)
            return {}

    async def admin(self, path: str, params: dict | None = None) -> dict:
        r = await self.http.post(path, params=params)
        r.raise_for_status()
        return r.json()


async def virtual_user(uid: int, api: Api, stats: Stats, stop_at: float, think: tuple[float, float], weights: dict[str, int], seed: int) -> None:
    rng = random.Random(seed + uid)
    names = list(weights)
    while time.time() < stop_at:
        persona = rng.choices(names, weights=[weights[n] for n in names])[0]
        customer, session = rng.choice(CUSTOMERS), f"lg-{uuid.uuid4().hex[:8]}"
        stats.sessions[persona] += 1

        async def say(msg: str, _p=persona, _c=customer, _s=session) -> dict:
            return await api.post(_p, "/chat", {"message": msg, "session_id": _s, "customer_id": _c, "channel": api.channel})

        async def confirm(ok: bool, _p=persona, _c=customer, _s=session) -> dict:
            return await api.post(_p, "/chat/confirm", {"session_id": _s, "approve": ok, "customer_id": _c, "channel": api.channel})

        async def rate(resp: dict, label: str, _s=session) -> None:
            if resp.get("trace_id"):
                try:
                    await api.http.post("/feedback", json={"session_id": _s, "trace_id": resp["trace_id"], "span_id": resp["span_id"], "label": label})
                    stats.feedback[label] += 1
                except Exception:  # noqa: BLE001
                    pass

        async def pause() -> None:
            await asyncio.sleep(rng.uniform(*think))

        ctx = Ctx(customer_id=customer, rng=rng, say=say, confirm=confirm, rate=rate, think=pause)
        await PERSONAS[persona][1](ctx)
        await asyncio.sleep(rng.uniform(*think))


async def periodic_topup(api: Api, stats: Stats, every: float, stop_at: float) -> None:
    """Keep demo balances healthy during long runs (data reset that keeps any active fault)."""
    while time.time() < stop_at:
        await asyncio.sleep(every)
        try:
            await api.admin("/admin/reset-demo", {"keep_faults": "true"})
            stats.event("demo data topped up (faults kept)")
        except Exception:  # noqa: BLE001
            pass


def parse_script(script: str) -> list[tuple[float, str]]:
    """'slow_llm@60,clear@180,reset@200' -> [(60,'slow_llm'), (180,'clear'), (200,'reset')]"""
    items = []
    for part in filter(None, (p.strip() for p in script.split(","))):
        m = re.fullmatch(r"([a-z_]+)@(\d+(?:\.\d+)?)", part)
        if not m:
            raise SystemExit(f"bad --script item {part!r}; expected name@seconds, e.g. slow_llm@60,clear@180")
        items.append((float(m.group(2)), m.group(1)))
    return sorted(items)


async def run_script(api: Api, stats: Stats, items: list[tuple[float, str]], start: float) -> None:
    for at, what in items:
        await asyncio.sleep(max(0, start + at - time.time()))
        path = {"clear": "/admin/faults/clear", "reset": "/admin/reset-demo"}.get(what, f"/admin/scenarios/{what}/activate")
        try:
            await api.admin(path)
            stats.event(f"{what}: applied")
            print(f"[{time.time() - start:6.0f}s] >>> {what}", flush=True)
        except Exception as e:  # noqa: BLE001
            stats.event(f"{what}: FAILED ({e})")
            print(f"[{time.time() - start:6.0f}s] >>> {what} FAILED: {e}", flush=True)


async def run(url: str, users: int, duration: float, think: tuple[float, float], script: str, mix: dict[str, int],
              seed: int, reset_first: bool, channel: str, reset_every: float = 0) -> Stats:
    stats = Stats()
    api = Api(url, stats, channel)
    items = parse_script(script)
    if reset_first:
        await api.admin("/admin/reset-demo")
        print("demo data reset")
    start = time.time()
    stats.started = start
    stop_at = start + duration
    tasks = [asyncio.create_task(virtual_user(i, api, stats, stop_at, think, mix, seed)) for i in range(users)]
    tasks.append(asyncio.create_task(run_script(api, stats, items, start)))
    if reset_every:
        tasks.append(asyncio.create_task(periodic_topup(api, stats, reset_every, stop_at)))

    async def live() -> None:
        while time.time() < stop_at:
            await asyncio.sleep(10)
            print(stats.live_line(), flush=True)

    printer = asyncio.create_task(live())
    await asyncio.gather(*tasks[:users])        # users finish after their current journey past stop_at
    printer.cancel()
    for background in tasks[users:]:
        background.cancel()
    try:
        await api.admin("/admin/faults/clear")  # never leave faults on after a run
    except Exception:  # noqa: BLE001
        pass
    await api.http.aclose()
    return stats
