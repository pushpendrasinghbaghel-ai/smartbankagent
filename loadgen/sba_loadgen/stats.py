from __future__ import annotations

import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field


def pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    v = sorted(values)
    return v[min(len(v) - 1, int(round(p / 100 * (len(v) - 1))))]


@dataclass
class Stats:
    started: float = field(default_factory=time.time)
    latencies: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))   # persona -> seconds
    sessions: Counter = field(default_factory=Counter)
    errors: Counter = field(default_factory=Counter)        # persona -> HTTP/transport errors
    outcomes: Counter = field(default_factory=Counter)      # "completed" | "awaiting_confirmation" | "blocked"
    routes: Counter = field(default_factory=Counter)
    feedback: Counter = field(default_factory=Counter)
    events: list[tuple[float, str]] = field(default_factory=list)   # (elapsed, text) fault timeline
    window: list[float] = field(default_factory=list)       # latencies since last live print
    window_errors: int = 0

    def turn(self, persona: str, seconds: float, ok: bool, outcome: str | None = None, route: str | None = None) -> None:
        self.latencies[persona].append(seconds)
        self.window.append(seconds)
        if not ok:
            self.errors[persona] += 1
            self.window_errors += 1
        if outcome:
            self.outcomes[outcome] += 1
        if route:
            self.routes[route] += 1

    def event(self, text: str) -> None:
        self.events.append((time.time() - self.started, text))

    def live_line(self) -> str:
        n, e = len(self.window), self.window_errors
        line = (f"[{time.time() - self.started:6.0f}s] last window: {n:3d} turns, {e} errors, "
                f"p50={pct(self.window, 50):.1f}s p95={pct(self.window, 95):.1f}s")
        self.window, self.window_errors = [], 0
        return line

    def report(self) -> str:
        total = sum(len(v) for v in self.latencies.values())
        elapsed = max(time.time() - self.started, 1e-9)
        allv = [x for v in self.latencies.values() for x in v]
        out = ["", "=" * 72, f"Load run: {elapsed:.0f}s, {total} turns ({total / elapsed:.2f}/s), "
               f"{sum(self.errors.values())} errors, {sum(self.sessions.values())} sessions", "=" * 72,
               f"{'persona':<18}{'sessions':>9}{'turns':>7}{'errors':>8}{'p50(s)':>9}{'p95(s)':>9}"]
        for name in sorted(self.latencies):
            v = self.latencies[name]
            out.append(f"{name:<18}{self.sessions[name]:>9}{len(v):>7}{self.errors[name]:>8}{pct(v, 50):>9.1f}{pct(v, 95):>9.1f}")
        out.append(f"{'ALL':<18}{sum(self.sessions.values()):>9}{total:>7}{sum(self.errors.values()):>8}{pct(allv, 50):>9.1f}{pct(allv, 95):>9.1f}")
        out.append(f"\noutcomes: {dict(self.outcomes)}\nroutes:   {dict(self.routes)}\nfeedback: {dict(self.feedback)}")
        if self.events:
            out.append("\nfault timeline:")
            out += [f"  +{t:5.0f}s  {text}" for t, text in self.events]
        return "\n".join(out)
