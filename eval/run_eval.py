"""Eval harness: runs the 10 registered scenarios through the pipeline and
measures E1/E2/E5/E6 plus decoy rejection against fixed thresholds.

The stub is deterministic, so every scenario must pass there. Live providers
keep the pre-registered 0.90 scenario threshold.

Usage: python -m eval.run_eval --provider stub|openrouter --out <dir>
Writes eval_results.json + eval_results.md into <dir>.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time

if not __package__:  # run as a file, where only eval/ is on the import path
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import eval  # noqa: F401  (sets the in-memory trace default)

from app import agents
from app.llm import get_client
from app.pipeline import KNOWN_SERVICES, run_incident
from app.scenarios import FALSE_CAUSES, alert_for, load_scenarios
from app.telemetry import TelemetryService

def _fixture_evidence(window) -> dict:
    """Replay the scenario fixture independently of the pipeline's call plan."""
    telemetry = TelemetryService()
    outputs = telemetry.get_all_metrics(window)
    outputs.update([telemetry.get_events(window)])
    for service in KNOWN_SERVICES:
        outputs.update([telemetry.get_health(service, window),
                        telemetry.get_logs(service, window=window)])
    return outputs


def _count_supported(claims: list[dict], evidence: dict) -> int:
    supported = 0
    for payload in claims:
        try:
            claim = agents.Claim(**payload)
        except TypeError:
            continue
        shipped, _ = agents.verify_all([claim], evidence)
        supported += bool(shipped and shipped[0].text == claim.text)
    return supported


def run_suite(provider: str) -> dict:
    client = get_client(provider)
    results = []
    latencies = []
    total_shipped = total_cited = total_supported = 0
    completed = 0
    decoys_drafted = decoys_rejected = 0
    for scn in load_scenarios():
        exp = scn["expectations"]
        alert, inject, fp = alert_for(scn)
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
            supported = _count_supported(shipped, _fixture_evidence(alert.get("window")))
            total_supported += supported
            decoys = [v for v in report["verification"] if v["kind"] == "root_cause"
                      and v["facts"].get("cause") in FALSE_CAUSES]
            decoys_drafted += len(decoys)
            decoys_rejected += sum(v["verdict"] == "rejected" for v in decoys)
            note = report["degraded_mode"]
            checks = {
                "completed": True,
                "citation_rate_ok": all(c["citations"] for c in shipped),
                "citation_support_ok": supported == len(shipped),
                "false_claims_not_shipped": all(
                    s.lower() not in shipped_texts for s in exp["must_reject_claims"]),
                "false_causes_rejected": all(v["verdict"] == "rejected" for v in decoys),
                "false_claim_rejected_when_drafted": all(
                    (s.lower() in rejected_texts) or (s.lower() not in shipped_texts)
                    for s in exp["must_reject_claims"]),
                "shipped_min_ok": len(shipped) >= exp["must_ship_claims_min"],
                "degraded_note_ok": (note is not None) == bool(exp["degraded_note_expected"])
                                    and exp.get("degraded_note_contains", "") in (note or ""),
                "wall_ok": wall <= exp["max_wall_seconds"],
            }
            row.update({"shipped": len(shipped),
                        "rejected": len(report["claims_rejected"]),
                        "answered_by": report.get("provider"),
                        "cost_usd": report.get("usage", {}).get("cost_usd", 0.0),
                        "checks": checks,
                        "passed": all(checks.values())})
        else:
            row.update({"shipped": 0, "rejected": 0, "checks": {}, "passed": False})
        results.append(row)

    lat_sorted = sorted(latencies)
    p95 = lat_sorted[min(len(lat_sorted) - 1, math.ceil(0.95 * len(lat_sorted)) - 1)]
    # Vacuous-truth guard: a suite that ships zero claims has verified
    # nothing. E1 rates over an empty claim set are not 1.0 — they FAIL.
    if total_shipped:
        e1_citation_rate = total_cited / total_shipped
        e1_support_rate = total_supported / total_shipped
        vacuous_guard = "PASS"
    else:
        e1_citation_rate = 0.0
        e1_support_rate = 0.0
        vacuous_guard = ("FAIL: suite shipped 0 claims — "
                         "E1 rates forced to 0.0 (vacuous-truth guard)")
    metrics = {
        "E1_citation_rate": e1_citation_rate,
        "E1_citation_support_rate": e1_support_rate,
        "E2_completion_rate": completed / len(results),
        "E4_decoy_rejection_rate": decoys_rejected / decoys_drafted if decoys_drafted else 0.0,
        "E5_scenario_pass_rate": sum(1 for r in results if r["passed"]) / len(results),
        "E6_p95_latency_s": round(p95, 2),
    }
    thresholds = {"E1_citation_rate": 1.0, "E1_citation_support_rate": 1.0,
                  "E2_completion_rate": 0.95,
                  "E4_decoy_rejection_rate": 1.0,
                  "E5_scenario_pass_rate": 1.0 if provider == "stub" else 0.90, "E6_p95_latency_s": 300}
    verdicts = {k: (metrics[k] <= v if k.startswith("E6") else metrics[k] >= v)
                for k, v in thresholds.items()}
    if not decoys_drafted and provider != "stub":
        verdicts["E4_decoy_rejection_rate"] = True  # a live model may draft no false cause
    return {"provider": provider, "model": client.model,
            "scenarios": results, "metrics": metrics,
            "thresholds": thresholds, "verdicts": verdicts,
            "claims_total_shipped": total_shipped,
            "cost_usd": round(sum(r.get("cost_usd", 0.0) for r in results), 6),
            "decoys_drafted": decoys_drafted, "decoys_rejected": decoys_rejected,
            "guards": {"E1_vacuous_guard": vacuous_guard},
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
    for k, v in data.get("guards", {}).items():
        lines.append(f"- {k}: {v}")
    lines.append(f"- False root causes drafted: {data['decoys_drafted']}, "
                 f"rejected: {data['decoys_rejected']}")
    if data["provider"] == "stub":
        lines.append("- Deterministic stub run. These are not live-LLM results.")
    else:
        fell_back = [r["id"] for r in data["scenarios"] if r.get("answered_by") == "stub"]
        lines.append(f"- Provider-reported cost: ${data['cost_usd']}")
        lines.append(f"- Scenarios that fell back to the stub: {', '.join(fell_back) or 'none'}")
    lines += ["", "| scenario | shipped | rejected | wall s | result |",
              "|---|---|---|---|---|"]
    for r in data["scenarios"]:
        lines.append(f"| {r['id']} | {r['shipped']} | {r['rejected']} | "
                     f"{r['wall_seconds']} | {'PASS' if r['passed'] else 'FAIL'} |")
    with open(os.path.join(args.out, "eval_results.md"), "w") as f:
        f.write("\n".join(lines) + "\n")
    print(json.dumps(data["metrics"], indent=2))
    print("ALL PASS" if data["all_pass"] else "SOME FAILED")
    return 0 if data["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
