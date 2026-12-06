"""Score triage on the synthetic labelled set. Offline by default; `--live` calls Gemini.

    python scripts/triage_eval.py            # keyword rules only
    AF_GEMINI_API_KEY=... python scripts/triage_eval.py --live

Only synthetic tickets are sent to the model. Output: accuracy per field, fallback rate and
latency, so the value of the model over the rules is measured rather than assumed.
"""

import argparse
import asyncio
import json
import os
import statistics
import sys
from pathlib import Path
from uuid import uuid4

from assetflow.modules.triage.domain import (
    Candidate,
    GuardrailViolationError,
    TicketText,
    prepare,
    rules_proposal,
    validate,
)
from assetflow.modules.triage.providers import GeminiProvider, ProviderError

DATA = Path(__file__).resolve().parent.parent / "tests" / "data" / "triage_eval.json"


def score(rows: list[dict[str, str]], predictions: list[tuple[str, str]]) -> dict[str, float]:
    n = len(rows)
    cat = sum(p[0] == r["category"] for p, r in zip(predictions, rows, strict=True))
    pri = sum(p[1] == r["priority"] for p, r in zip(predictions, rows, strict=True))
    return {"category": cat / n, "priority": pri / n}


def run_rules(rows: list[dict[str, str]]) -> list[tuple[str, str]]:
    out = []
    for r in rows:
        p = rules_proposal(prepare(TicketText(r["title"], r["description"])), [])
        out.append((p.category.value, p.priority.value))
    return out


async def run_live(rows: list[dict[str, str]]) -> tuple[list[tuple[str, str]], dict[str, float]]:
    key = os.environ.get("AF_GEMINI_API_KEY")
    if not key:
        sys.exit("set AF_GEMINI_API_KEY to run --live")
    provider = GeminiProvider(
        api_key=key,
        model=os.environ.get("AF_GEMINI_MODEL", "gemini-3.1-flash-lite"),
        timeout_s=30,
        min_interval_s=4.5,
    )
    candidates = [Candidate(uuid4(), 0)]
    preds: list[tuple[str, str]] = []
    latencies: list[float] = []
    fallbacks = 0
    try:
        for r in rows:
            ticket = prepare(TicketText(r["title"], r["description"]))
            try:
                result = await provider.propose(ticket, candidates)
                p = validate(result.raw, candidates, 0.75)
                latencies.append(result.latency_ms)
            except (ProviderError, GuardrailViolationError):
                fallbacks += 1
                p = rules_proposal(ticket, candidates)
            preds.append((p.category.value, p.priority.value))
    finally:
        await provider.aclose()
    stats = {"fallback_rate": fallbacks / len(rows)}
    if latencies:
        latencies.sort()
        stats["latency_p50_ms"] = statistics.median(latencies)
        stats["latency_p95_ms"] = latencies[max(int(len(latencies) * 0.95) - 1, 0)]
    return preds, stats


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    rows = json.loads(DATA.read_text(encoding="utf-8"))
    report = {"tickets": len(rows), "rules": score(rows, run_rules(rows))}
    if args.live:
        preds, stats = asyncio.run(run_live(rows))
        report["llm"] = {**score(rows, preds), **stats}
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
