"""B5 eval harness: runs the 10 pre-registered scenarios (fallback scope)
through the pipeline and measures E1/E2/E5/E6 against EVAL_PLAN thresholds.

Usage: python -m eval.run_eval --provider stub|openrouter --out <dir>
Writes eval_results.json + eval_results.md into <dir>.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import time

from app.llm import get_client
from app.pipeline import run_incident

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _alert_for(scn: dict) -> tuple[dict, bool, str | None]:
    inp = scn["input"]
    if inp.get("format") == "raw_log":
        alert = {"raw": inp.get("raw") or inp.get("summary", ""),
                 "severity": inp.get("severity", "critical")}
    else:
        alert = {"service": inp.get("service", "payments-api"),
                 "severity": inp.get("severity", "critical"),
                 "signal": inp.get("summary", "")}
    if inp.get("window") == "first_10_minutes":
        alert["window"] = ["02:00", "02:10"]
    return alert, bool(scn.get("inject_failures")), inp.get("failure_point")


def run_suite(provider: str) -> dict:
    client = get_client(provider)
    results = []
    latencies = []
    total_shipped = total_cited = 0
    completed = 0
    scenario_files = sorted(
        f for f in os.listdir(os.path.join(ROOT, "scenarios"))
        if f.endswith(".json"))
    for fname in scenario_files:
        with open(os.path.join(ROOT, "scenarios", fname)) as f:
            scn = json.load(f)
        exp = scn["expectations"]
        alert, inject, fp = _alert_for(scn)
        t0 = time.monotonic()
        error = None
        try:
            report = run_incident(alert, client=client, inject=inject,
                                  failure_point=fp)
        except Exception as e:  # noqa: BLE001 - recorded as a failed run
            report, error = None, f"{type(e).__name__}: {e}"
        wall = time.monotonic() - t0
        latencies.append(wall)
        row = {"id": scn["id"], "name": scn["name"], "wall_seconds": round(wall, 2),
               "error": error}
        if report is not None:
            completed += 1
            shipped = report["claims_shipped"]
            rejected_texts = " ".join(x["text"] for x in report["claims_rejected"]).lower()
            shipped_texts = " ".join(c["text"] for c in shipped).lower()
            total_shipped += len(shipped)
            total_cited += sum(1 for c in shipped if c["citations"])
            checks = {
                "completed": True,
                "citation_rate_ok": all(c["citations"] for c in shipped),
                "false_claims_not_shipped": all(
                    s.lower() not in shipped_texts for s in exp["must_reject_claims"]),
                "false_claim_rejected_when_drafted": all(
                    (s.lower() in rejected_texts) or (s.lower() not in shipped_texts)
                    for s in exp["must_reject_claims"]),
                "shipped_min_ok": len(shipped) >= exp["must_ship_claims_min"],
                "degraded_note_ok": (report["degraded_mode"] is not None)
                                    == bool(exp["degraded_note_expected"]),
                "wall_ok": wall <= exp["max_wall_seconds"],
            }
            row.update({"shipped": len(shipped),
                        "rejected": len(report["claims_rejected"]),
                        "checks": checks,
                        "passed": all(checks.values())})
        else:
            row.update({"shipped": 0, "rejected": 0, "checks": {}, "passed": False})
        results.append(row)

    lat_sorted = sorted(latencies)
    p95 = lat_sorted[min(len(lat_sorted) - 1, math.ceil(0.95 * len(lat_sorted)) - 1)]
    metrics = {
        "E1_citation_rate": (total_cited / total_shipped) if total_shipped else 1.0,
        "E2_completion_rate": completed / len(results),
        "E5_scenario_pass_rate": sum(1 for r in results if r["passed"]) / len(results),
        "E6_p95_latency_s": round(p95, 2),
    }
    thresholds = {"E1_citation_rate": 1.0, "E2_completion_rate": 0.95,
                  "E5_scenario_pass_rate": 0.90, "E6_p95_latency_s": 300}
    verdicts = {k: (metrics[k] <= v if k.startswith("E6") else metrics[k] >= v)
                for k, v in thresholds.items()}
    return {"provider": provider, "model": client.model,
            "scenarios": results, "metrics": metrics,
            "thresholds": thresholds, "verdicts": verdicts,
            "all_pass": all(verdicts.values())}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", default="stub")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    data = run_suite(args.provider)
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "eval_results.json"), "w") as f:
        json.dump(data, f, indent=2)
    lines = [f"# Eval results — provider: {data['provider']} ({data['model']})", ""]
    for k, v in data["metrics"].items():
        lines.append(f"- {k}: {v} (threshold {data['thresholds'][k]}) — "
                     f"{'PASS' if data['verdicts'][k] else 'FAIL'}")
    lines += ["", "| scenario | shipped | rejected | wall s | result |",
              "|---|---|---|---|---|"]
    for r in data["scenarios"]:
        lines.append(f"| {r['id']} | {r['shipped']} | {r['rejected']} | "
                     f"{r['wall_seconds']} | {'PASS' if r['passed'] else 'FAIL'} |")
    with open(os.path.join(args.out, "eval_results.md"), "w") as f:
        f.write("\n".join(lines) + "\n")
    print(json.dumps(data["metrics"], indent=2))
    print("ALL PASS" if data["all_pass"] else "SOME FAILED")


if __name__ == "__main__":
    main()
