"""Open-loop HTTP load test against a running API, with the SLOs as pass/fail thresholds.

Why open loop: requests are *scheduled* at a fixed rate and latency is measured from the scheduled
time, not from when the client got round to sending. A slow server therefore shows up as latency
instead of silently lowering the request rate (coordinated omission).

    python scripts/loadtest.py smoke
    python scripts/loadtest.py baseline --rate 50 --duration 120
    python scripts/loadtest.py peak
    python scripts/loadtest.py login --concurrency 8 --duration 20

Needs a tenant with data (see `scripts/perf_explain.py --seed-only`: tenant `perf`, admin
`admin@perf.test`). Server-side limits must be raised for the run, because 50 req/s from one user
is far above the per-user limit; see docs/07-performance-plan.md section 12 for the exact setup.
The load generator shares the machine with the server and the database, so absolute numbers are
indicative only.
"""

import argparse
import asyncio
import json
import random
import re
import statistics
import sys
import time
import uuid
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

# (p95 ms, p99 ms) from docs/00-requirements.md section 4 and docs/07-performance-plan.md section 1.
SLO = {"read": (100, 250), "report": (100, 250), "write": (150, 400), "login": (500, 800)}
MAX_ERROR_RATE = 0.001
CSRF = {"X-AF-CSRF": "1"}


@dataclass
class Sample:
    cls: str
    name: str
    status: int
    ms: float


@dataclass
class Recorder:
    samples: list[Sample] = field(default_factory=list)
    errors: int = 0
    throttled: int = 0

    def add(self, cls: str, name: str, status: int, ms: float) -> None:
        self.samples.append(Sample(cls, name, status, ms))
        if status == 429:
            self.throttled += 1
        elif status >= 400 or status == 0:
            self.errors += 1


class Session:
    """One logged-in client with a token that is refreshed before it expires."""

    def __init__(self, base: str) -> None:
        self.http = httpx.AsyncClient(
            base_url=base,
            timeout=15,
            limits=httpx.Limits(max_connections=300, max_keepalive_connections=300),
        )
        self.token = ""
        self._refresher: asyncio.Task[None] | None = None

    async def login(self, tenant: str, email: str, password: str) -> None:
        r = await self.http.post(
            "/api/v1/auth/login", json={"tenant": tenant, "email": email, "password": password}
        )
        r.raise_for_status()
        self.token = r.json()["access_token"]
        self._refresher = asyncio.create_task(self._refresh_loop(r.json()["expires_in"]))

    async def _refresh_loop(self, ttl: int) -> None:
        while True:
            await asyncio.sleep(max(ttl * 0.7, 10))
            r = await self.http.post("/api/v1/auth/refresh", headers=CSRF)
            if r.status_code == 200:
                self.token = r.json()["access_token"]
                ttl = r.json()["expires_in"]

    async def aclose(self) -> None:
        if self._refresher:
            self._refresher.cancel()
        await self.http.aclose()

    def headers(self, **extra: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}", **extra}


class Workload:
    """The 90:10 read/write mix. Weights are per 100 requests."""

    def __init__(self, session: Session, ticket_ids: list[str], asset_ids: list[str]) -> None:
        self.s = session
        self.tickets = ticket_ids
        self.assets = asset_ids
        self.table: list[tuple[int, str, str, Callable[[], Awaitable[httpx.Response]]]] = [
            (22, "read", "tickets_list", lambda: self.get("/api/v1/tickets?limit=50")),
            (
                10,
                "read",
                "tickets_by_state",
                lambda: self.get("/api/v1/tickets?limit=50&state=in_progress"),
            ),
            (
                18,
                "read",
                "ticket_detail",
                lambda: self.get(f"/api/v1/tickets/{self.pick(self.tickets)}"),
            ),
            (10, "read", "assets_list", lambda: self.get("/api/v1/assets?limit=50")),
            (
                10,
                "read",
                "asset_detail",
                lambda: self.get(f"/api/v1/assets/{self.pick(self.assets)}"),
            ),
            (5, "read", "notifications", lambda: self.get("/api/v1/me/notifications?limit=50")),
            (3, "report", "report_sla", lambda: self.get("/api/v1/reports/sla")),
            (3, "report", "report_volume", lambda: self.get("/api/v1/reports/ticket-volume")),
            (3, "report", "report_counts", lambda: self.get("/api/v1/reports/asset-state-counts")),
            (3, "report", "report_mttr", lambda: self.get("/api/v1/reports/mttr")),
            (3, "report", "report_utilisation", lambda: self.get("/api/v1/reports/utilisation")),
            (5, "write", "ticket_create", self.create_ticket),
            (5, "write", "comment_create", self.comment),
        ]
        assert sum(w for w, *_ in self.table) == 100

    @staticmethod
    def pick(ids: list[str]) -> str:
        return random.choice(ids)  # noqa: S311 - load shape, not security

    async def get(self, path: str) -> httpx.Response:
        return await self.s.http.get(path, headers=self.s.headers())

    async def create_ticket(self) -> httpx.Response:
        body = {
            "title": f"Load test {uuid.uuid4().hex[:8]}",
            "description": "synthetic",
            "category": "software",
        }
        r = await self.s.http.post(
            "/api/v1/tickets",
            json=body,
            headers=self.s.headers(**{"Idempotency-Key": str(uuid.uuid4())}),
        )
        if r.status_code == 201:
            self.tickets.append(r.json()["id"])
        return r

    async def comment(self) -> httpx.Response:
        return await self.s.http.post(
            f"/api/v1/tickets/{self.pick(self.tickets)}/comments",
            json={"body": "synthetic load-test comment", "visibility": "public"},
            headers=self.s.headers(),
        )

    def draw(self) -> tuple[str, str, Callable[[], Awaitable[httpx.Response]]]:
        point = random.uniform(0, 100)  # noqa: S311
        acc = 0.0
        for weight, cls, name, fn in self.table:
            acc += weight
            if point <= acc:
                return cls, name, fn
        return self.table[-1][1:]  # pragma: no cover


async def fire(
    rec: Recorder, intended: float, cls: str, name: str, fn: Callable[[], Awaitable[httpx.Response]]
) -> None:
    try:
        response = await fn()
        status = response.status_code
    except httpx.HTTPError:
        status = 0
    rec.add(cls, name, status, (time.perf_counter() - intended) * 1000)


async def run_stage(w: Workload, rec: Recorder, rate: float, seconds: float) -> None:
    """Open loop: request i is due at start + i / rate, whatever happened to earlier ones."""
    start = time.perf_counter()
    pending: set[asyncio.Task[None]] = set()
    total = int(rate * seconds)
    for i in range(total):
        due = start + i / rate
        delay = due - time.perf_counter()
        if delay > 0:
            await asyncio.sleep(delay)
        cls, name, fn = w.draw()
        task = asyncio.create_task(fire(rec, due, cls, name, fn))
        pending.add(task)
        task.add_done_callback(pending.discard)
    if pending:
        await asyncio.gather(*pending)


async def sample_server(base: str, token: str, stop: asyncio.Event) -> dict[str, float]:
    """Once a second, read the server's own gauges so pool pressure and queue growth are visible."""
    peaks: dict[str, float] = defaultdict(float)
    if not token:
        return peaks
    async with httpx.AsyncClient(base_url=base, timeout=5) as client:
        while not stop.is_set():
            try:
                text = (
                    await client.get("/metrics", headers={"Authorization": f"Bearer {token}"})
                ).text
            except httpx.HTTPError:
                text = ""
            for name, key in (
                ("af_http_requests_in_flight", "in_flight"),
                ('af_db_pool_connections{state="checked_out"}', "pool_checked_out"),
                ('af_db_pool_connections{state="overflow"}', "pool_overflow"),
                ("af_outbox_pending_events", "outbox_pending"),
            ):
                m = re.search(rf"^{re.escape(name)} (\S+)$", text, re.MULTILINE)
                if m:
                    peaks[key] = max(peaks[key], float(m[1]))
            await asyncio.sleep(1)
    return peaks


def pct(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))]


def summarise(rec: Recorder, label: str, seconds: float) -> dict[str, Any]:
    by_class: dict[str, list[float]] = defaultdict(list)
    for s in rec.samples:
        by_class[s.cls].append(s.ms)
    total = len(rec.samples)
    out: dict[str, Any] = {
        "scenario": label,
        "requests": total,
        "achieved_rps": round(total / seconds, 1) if seconds else 0,
        "errors": rec.errors,
        "throttled_429": rec.throttled,
        "error_rate": round(rec.errors / total, 5) if total else 0,
        "classes": {},
        "failed": [],
    }
    for cls, values in sorted(by_class.items()):
        p95_limit, p99_limit = SLO[cls]
        row = {
            "n": len(values),
            "p50": round(statistics.median(values), 1),
            "p95": round(pct(values, 0.95), 1),
            "p99": round(pct(values, 0.99), 1),
            "max": round(max(values), 1),
            "slo_p95": p95_limit,
            "slo_p99": p99_limit,
        }
        out["classes"][cls] = row
        if row["p95"] > p95_limit:
            out["failed"].append(f"{cls} p95 {row['p95']} ms > {p95_limit} ms")
        if row["p99"] > p99_limit:
            out["failed"].append(f"{cls} p99 {row['p99']} ms > {p99_limit} ms")
    breakdown: dict[str, int] = defaultdict(int)
    for s in rec.samples:
        if (s.status >= 400 and s.status != 429) or s.status == 0:
            breakdown[f"{s.name} -> {s.status}"] += 1
    out["error_breakdown"] = dict(breakdown)
    if out["error_rate"] > MAX_ERROR_RATE:
        out["failed"].append(f"error rate {out['error_rate']:.3%} > {MAX_ERROR_RATE:.1%}")
    return out


def show(result: dict[str, Any], peaks: dict[str, float]) -> None:
    print(
        f"\n== {result['scenario']}: {result['requests']} requests, "
        f"{result['achieved_rps']} req/s, {result['errors']} errors, "
        f"{result['throttled_429']} throttled"
    )
    print(f"{'class':8} {'n':>7} {'p50':>8} {'p95':>8} {'p99':>8} {'max':>8}   SLO p95/p99")
    for cls, row in result["classes"].items():
        print(
            f"{cls:8} {row['n']:>7} {row['p50']:>8} {row['p95']:>8} {row['p99']:>8} "
            f"{row['max']:>8}   {row['slo_p95']}/{row['slo_p99']}"
        )
    if result["error_breakdown"]:
        print("errors:", result["error_breakdown"])
    if peaks:
        print("server peaks:", ", ".join(f"{k}={v:g}" for k, v in sorted(peaks.items())))
    print("RESULT:", "PASS" if not result["failed"] else "FAIL: " + "; ".join(result["failed"]))


async def prepare(args: argparse.Namespace) -> tuple[Session, Workload]:
    session = Session(args.base_url)
    await session.login(args.tenant, args.email, args.password)
    tickets = (
        await session.http.get("/api/v1/tickets?limit=100", headers=session.headers())
    ).json()["items"]
    assets = (await session.http.get("/api/v1/assets?limit=100", headers=session.headers())).json()[
        "items"
    ]
    return session, Workload(session, [t["id"] for t in tickets], [a["id"] for a in assets])


async def staged(
    args: argparse.Namespace, label: str, stages: list[tuple[float, float]]
) -> dict[str, Any]:
    session, workload = await prepare(args)
    stop = asyncio.Event()
    sampler = asyncio.create_task(sample_server(args.base_url, args.metrics_token, stop))
    try:
        warm = Recorder()
        await run_stage(workload, warm, 20, 5)  # warm-up: connections, plans, caches (discarded)
        rec = Recorder()
        began = time.perf_counter()
        for rate, seconds in stages:
            print(f"  stage: {rate:g} req/s for {seconds:g}s", flush=True)
            await run_stage(workload, rec, rate, seconds)
        elapsed = time.perf_counter() - began
    finally:
        stop.set()
        peaks = await sampler
        await session.aclose()
    result = summarise(rec, label, elapsed)
    result["server_peaks"] = dict(peaks)
    show(result, dict(peaks))
    return result


async def login_storm(args: argparse.Namespace) -> dict[str, Any]:
    """Closed loop on purpose: how many Argon2 logins per second can the service sustain?"""
    admin = Session(args.base_url)
    await admin.login(args.tenant, args.email, args.password)
    email = f"loadtest-{uuid.uuid4().hex[:8]}@perf.test"
    password = "load-test-password-1"
    created = await admin.http.post(
        "/api/v1/users",
        json={
            "email": email,
            "display_name": "Load test",
            "password": password,
            "role": "requester",
        },
        headers=admin.headers(),
    )
    created.raise_for_status()
    rec = Recorder()
    deadline = time.perf_counter() + args.duration

    async def worker() -> None:
        async with httpx.AsyncClient(base_url=args.base_url, timeout=30) as client:
            while time.perf_counter() < deadline:
                t = time.perf_counter()
                try:
                    r = await client.post(
                        "/api/v1/auth/login",
                        json={"tenant": args.tenant, "email": email, "password": password},
                    )
                    status = r.status_code
                except httpx.HTTPError:
                    status = 0
                rec.add("login", "login", status, (time.perf_counter() - t) * 1000)

    await asyncio.gather(*(worker() for _ in range(args.concurrency)))
    await admin.aclose()
    result = summarise(rec, f"login storm, {args.concurrency} concurrent", args.duration)
    show(result, {})
    return result


async def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("scenario", choices=["smoke", "baseline", "peak", "login"])
    p.add_argument("--base-url", default="http://127.0.0.1:8001")
    p.add_argument("--tenant", default="perf")
    p.add_argument("--email", default="admin@perf.test")
    p.add_argument("--password", default="x" * 14)
    p.add_argument("--metrics-token", default="")
    p.add_argument("--rate", type=float, default=50)
    p.add_argument("--duration", type=float, default=120)
    p.add_argument("--concurrency", type=int, default=8)
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    if args.scenario == "smoke":
        result = await staged(args, "smoke (5 req/s, 20 s)", [(5, 20)])
    elif args.scenario == "baseline":
        result = await staged(args, f"baseline ({args.rate:g} req/s)", [(args.rate, args.duration)])
    elif args.scenario == "peak":
        steps = [(50, 20), (100, 30), (150, 30), (200, 30)]
        result = await staged(args, "peak ramp 50 -> 200 req/s", steps)
    else:
        result = await login_storm(args)
    if args.out:
        args.out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return 1 if result["failed"] else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
