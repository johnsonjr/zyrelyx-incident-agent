"""Latency of the free stub pipeline, measured in process.

Two groups, reported apart because retries wait on purpose:
  normal       — the core outage with three false claims injected, so every
                 run also verifies and writes counterfactual notes
  tool_failure — the same run with a metrics 429 and a logs 500 to absorb

Times cover run_incident only: no HTTP, page rendering or trace database.
Every run is checked, and the exit code is 1 if any run errors, returns the
wrong result or takes longer than its limit.

Usage: python -m eval.bench_latency [--runs 100] [--failure-runs 50] [--out PATH]
PATH is a .json file, or a directory to hold bench_latency.json. A .md summary
is written beside it.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import platform
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from app import pipeline, tracing
from app.demo import FALSE_CLAIMS
from app.llm import StubLLM

STAGES = ("triage", "collect", "draft", "verify", "report")
# Generous on purpose: they catch a hang or a large regression, not a slow machine.
NORMAL_LIMIT_MS = 500.0
FAILURE_LIMIT_MS = 1500.0


def percentile(values: list[float], share: float) -> float:
    """Nearest rank: always a time that was really measured."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


def _stats(values: list[float]) -> dict:
    return {"p50": round(percentile(values, 0.50), 3), "p95": round(percentile(values, 0.95), 3),
            "max": round(max(values), 3)}


def _problems(report: dict, inject: bool, notes_timed: int) -> list[str]:
    """Why this run's time can't be trusted, if it can't."""
    rejected = {r["claim_id"]: r for r in report["claims_rejected"]}
    absorbed = [n for n in report["degraded_notes"] if "absorbed by retry" in n]
    checks = {
        "did not run on the free stub": report["provider"] == "stub" and report["usage"]["cost_usd"] == 0,
        "did not finish every stage": [(s["name"], s["status"]) for s in report["stages"]]
                                      == [(name, "done") for name in STAGES],
        "shipped fewer than 8 claims": len(report["claims_shipped"]) >= 8,
        "did not reject every injected false claim": all(c.id in rejected for c in FALSE_CLAIMS),
        "left a rejected claim without a counterfactual note": all(
            r.get("counterfactual", {}).get("condition") for r in rejected.values()),
        "did not time every counterfactual note": notes_timed == len(report["claims_rejected"]),
        "did not absorb exactly the injected failures":
            len(report["degraded_notes"]) == len(absorbed) == (2 if inject else 0),
    }
    return [problem for problem, ok in checks.items() if not ok]


def measure(runs: int, inject: bool, limit_ms: float) -> dict:
    """Time `runs` runs after one extra first run, which is checked and shown
    on its own because it includes one-time setup."""
    times: dict[str, list[float]] = {name: [] for name in ("total", *STAGES, "counterfactual")}
    failures: list[str] = []
    first_ms = None
    note_times: list[float] = []
    write_note = pipeline.counterfactual

    def timed_note(*args):
        started = time.perf_counter()
        try:
            return write_note(*args)
        finally:
            note_times.append((time.perf_counter() - started) * 1000)

    with mock.patch.object(pipeline, "counterfactual", timed_note):
        for number in range(runs + 1):
            label = f"run {number}" if number else "first run"
            note_times.clear()
            started = time.perf_counter()
            try:
                report = pipeline.run_incident(client=StubLLM(), inject=inject,
                                               extra_claims=list(FALSE_CLAIMS))
                total = (time.perf_counter() - started) * 1000
                problems = _problems(report, inject, len(note_times))
            except Exception as error:  # noqa: BLE001 - recorded, and fails the benchmark
                failures.append(f"{label} raised {type(error).__name__}: {error}")
                continue
            failures += [f"{label} {problem}" for problem in problems]
            if total > limit_ms:
                failures.append(f"{label} took {total:.1f} ms, over the {limit_ms:g} ms limit")
            if not number:
                first_ms = round(total, 3)
                continue
            times["total"].append(total)
            times["counterfactual"].append(sum(note_times))
            for stage in report["stages"]:
                times[stage["name"]].append(stage["duration_ms"])

    return {"runs": runs, "measured": len(times["total"]), "limit_ms": limit_ms,
            "first_run_ms": first_ms,
            "latency_ms": {name: _stats(values) if values else None for name, values in times.items()},
            "failures": failures, "passed": not failures and len(times["total"]) == runs}


def run_benchmark(runs: int = 100, failure_runs: int = 50, *, normal_limit_ms: float = NORMAL_LIMIT_MS,
                  failure_limit_ms: float = FAILURE_LIMIT_MS) -> dict:
    groups = {"normal": measure(runs, False, normal_limit_ms),
              "tool_failure": measure(failure_runs, True, failure_limit_ms)}
    return {"benchmark": "stub latency, in process",
            "measured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "environment": {"python": platform.python_version(), "system": platform.system(),
                            "machine": platform.machine(), "cpus": os.cpu_count()},
            "groups": groups, "passed": all(g["passed"] for g in groups.values())}


def summary(data: dict) -> str:
    env = data["environment"]
    titles = {"normal": "Normal runs", "tool_failure": "Runs with injected tool failures"}
    lines = ["# Stub latency benchmark", "",
             f"{data['measured_at']}, Python {env['python']} on {env['system']} {env['machine']}, "
             f"{env['cpus']} CPUs. In process, $0 API spend.", ""]
    for key, group in data["groups"].items():
        lines += [f"## {titles[key]}: {'PASS' if group['passed'] else 'FAIL'}", "",
                  f"{group['measured']} of {group['runs']} runs measured, limit {group['limit_ms']:g} ms each. "
                  + (f"First run, not counted below: {group['first_run_ms']:.2f} ms."
                     if group["first_run_ms"] is not None else "The first run did not finish."), "",
                  "| ms | p50 | p95 | max |", "|---|---|---|---|"]
        for name, stats in group["latency_ms"].items():
            label = {"total": "**total**", "counterfactual": "counterfactual notes (part of verify)",
                     "collect": "collect (includes retry waits)"}.get(name, name)
            values = [f"{stats[k]:.2f}" for k in ("p50", "p95", "max")] if stats else ["none"] * 3
            lines.append(f"| {label} | {' | '.join(values)} |")
        lines += ["", *(f"- {failure}" for failure in group["failures"]), *([""] if group["failures"] else [])]
    return "\n".join(lines).rstrip() + "\n"


def _count(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


def _limit(text: str) -> float:
    value = float(text)
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError("must be a positive number")
    return value


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Measure stub pipeline latency.")
    ap.add_argument("--runs", type=_count, default=100, help="normal runs (default 100)")
    ap.add_argument("--failure-runs", type=_count, default=50,
                    help="runs with injected tool failures (default 50)")
    ap.add_argument("--max-ms", type=_limit, default=NORMAL_LIMIT_MS,
                    help="limit for any normal run (default 500)")
    ap.add_argument("--max-failure-ms", type=_limit, default=FAILURE_LIMIT_MS,
                    help="limit for any run with tool failures (default 1500)")
    ap.add_argument("--out", type=Path, help="a .json file, or a directory for bench_latency.json")
    args = ap.parse_args(argv)
    if tracing.STORE.database is not None:
        ap.error("unset TRACE_DB_PATH first: these runs would push out the traces saved there")

    data = run_benchmark(args.runs, args.failure_runs, normal_limit_ms=args.max_ms,
                         failure_limit_ms=args.max_failure_ms)
    if args.out:
        path = args.out if args.out.suffix == ".json" else args.out / "bench_latency.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2) + "\n")
        path.with_suffix(".md").write_text(summary(data))
    print(summary(data))
    print("PASS" if data["passed"] else "FAIL")
    return 0 if data["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
