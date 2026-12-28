"""B5 eval harness: runs the 10 pre-registered scenarios (fallback scope)
through the pipeline and measures E1/E2/E5/E6 against EVAL_PLAN thresholds.

Usage: python -m eval.run_eval --provider stub|openrouter [--suite v1|v2] --out <dir>
Writes eval_results.json + eval_results.md into <dir>.

Suites select which registered expectations apply. v1 is the original
pre-registration in scenarios/. v2 is v1 with the files in scenarios/v2/
replacing the scenarios they name, so each scenario still runs once.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import time

from app import agents
from app.llm import get_client
from app.pipeline import KNOWN_SERVICES, run_incident
from app.telemetry import TelemetryService

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCENARIO_DIR = os.path.join(ROOT, "scenarios")
SUITES = ("v1", "v2")

# Each registered false claim, as the structured claim the verifier must reject.
DECOYS = {
    "tls certificate expired": ("root_cause", ["logs:payments-api"], {"cause": "tls_expiry"}),
}
_DECOY_PREFIX = "eval-decoy-"


def _read_scenarios(directory: str, version: str) -> dict[str, dict]:
    found = {}
    for fname in sorted(f for f in os.listdir(directory) if f.endswith(".json")):
        path = os.path.join(directory, fname)
        with open(path) as f:
            scenario = json.load(f)
        source = os.path.relpath(path, os.path.dirname(SCENARIO_DIR)).replace(os.sep, "/")
        if scenario["id"] != fname.removesuffix(".json"):
            raise ValueError(f"{source}: id {scenario['id']!r} does not match the file name")
        if scenario.get("expectation_version", "v1") != version:
            raise ValueError(f"{source}: expected expectation_version {version!r}")
        found[scenario["id"]] = {"scenario": scenario, "version": version, "source": source}
    return found


def load_suite(suite: str) -> list[dict]:
    """Scenarios for a suite, one entry per id, each with the version and file
    its expectations came from."""
    if suite not in SUITES:
        raise ValueError(f"unknown suite {suite!r}; choose one of {', '.join(SUITES)}")
    entries = _read_scenarios(SCENARIO_DIR, "v1")
    if suite != "v1":
        for sid, entry in _read_scenarios(os.path.join(SCENARIO_DIR, suite), suite).items():
            if sid not in entries or entry["scenario"].get("supersedes") != entries[sid]["source"]:
                raise ValueError(f"{entry['source']}: must supersede the v1 file for {sid!r}")
            entries[sid] = entry
    return [entries[sid] for sid in sorted(entries)]


def _decoy_claims(scn: dict) -> list[agents.Claim]:
    phrases = scn["expectations"]["must_reject_claims"]
    if not phrases:
        raise ValueError(f"{scn['id']}: no must_reject_claims, so nothing would be checked")
    claims = []
    for i, phrase in enumerate(phrases, 1):
        key = phrase.casefold().removeprefix("the ")
        if key not in DECOYS:
            raise ValueError(f"{scn['id']}: no structured decoy for {phrase!r}")
        kind, citations, facts = DECOYS[key]
        claims.append(agents.Claim(f"{_DECOY_PREFIX}{i}", phrase, kind, list(citations), dict(facts)))
    return claims


def _decoy_verdict(decoy: agents.Claim, report: dict) -> dict:
    """A decoy passes only if it is absent from the shipped claims, by id,
    wording and structured meaning, and is on record as rejected for the
    reason this run's evidence calls for."""
    shipped = any(c["id"] == decoy.id or decoy.text.casefold() in c["text"].casefold()
                  or (c["kind"], c["facts"]) == (decoy.kind, decoy.facts)
                  for c in report["claims_shipped"])
    records = [r for r in report["claims_rejected"] if r["claim_id"] == decoy.id]
    record = records[0] if len(records) == 1 else {}
    captured = all(cid in report["tool_outputs"] for cid in decoy.citations)
    expected_code = "unsupported_root_cause" if captured else "unknown_evidence"
    rejected = (record.get("reason_code") == expected_code and bool(record.get("reason"))
                and record.get("citations") == decoy.citations)
    return {"claim_id": decoy.id, "text": decoy.text, "shipped": shipped, "rejected": rejected,
            "reason_code": record.get("reason_code"), "reason": record.get("reason")}


def _alert_for(scn: dict) -> tuple[dict, bool, str | None]:
    inp = scn["input"]
    if inp.get("format") == "raw_log":
        alert = {"raw": inp.get("raw") or inp.get("raw_log") or inp.get("summary", ""),
                 "severity": inp.get("severity", "critical")}
    else:
        alert = {"service": inp.get("service", "payments-api"),
                 "severity": inp.get("severity", "critical"),
                 "signal": inp.get("summary", "")}
    if inp.get("window") == "first_10_minutes":
        alert["window"] = ["02:00", "02:10"]
    return alert, bool(scn.get("inject_failures")), inp.get("failure_point")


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


def run_suite(provider: str, suite: str = "v1") -> dict:
    entries = load_suite(suite)
    client = get_client(provider)
    results = []
    latencies = []
    total_shipped = total_cited = total_supported = 0
    completed = 0
    for entry in entries:
        scn = entry["scenario"]
        exp = scn["expectations"]
        decoys = _decoy_claims(scn)
        alert, inject, fp = _alert_for(scn)
        t0 = time.monotonic()
        error = None
        try:
            report = run_incident(alert, client=client, inject=inject,
                                  failure_point=fp, extra_claims=decoys)
        except Exception as e:  # noqa: BLE001 - recorded as a failed run
            report, error = None, f"{type(e).__name__}: {e}"
        wall = time.monotonic() - t0
        latencies.append(wall)
        row = {"id": scn["id"], "name": scn["name"],
               "expectations": entry["version"], "source": entry["source"],
               "wall_seconds": round(wall, 2),
               "error": error}
        if report is not None:
            completed += 1
            shipped = report["claims_shipped"]
            drafted_rejected = [r for r in report["claims_rejected"]
                                if not r["claim_id"].startswith(_DECOY_PREFIX)]
            decoy_verdicts = [_decoy_verdict(d, report) for d in decoys]
            total_shipped += len(shipped)
            total_cited += sum(1 for c in shipped if c["citations"])
            supported = _count_supported(shipped, _fixture_evidence(alert.get("window")))
            total_supported += supported
            checks = {
                "completed": True,
                "citation_rate_ok": all(c["citations"] for c in shipped),
                "citation_support_ok": supported == len(shipped),
                "false_claims_not_shipped": not any(v["shipped"] for v in decoy_verdicts),
                "false_claims_rejected_with_reason": all(v["rejected"] for v in decoy_verdicts),
                "rejections_explained": all(
                    r["reason_code"] in agents.REJECTION_CODES and r["reason"]
                    for r in report["claims_rejected"]),
                "shipped_min_ok": len(shipped) >= exp["must_ship_claims_min"],
                "degraded_note_ok": (report["degraded_mode"] is not None)
                                    == bool(exp["degraded_note_expected"]),
                "wall_ok": wall <= exp["max_wall_seconds"],
            }
            row.update({"shipped": len(shipped),
                        "rejected": len(drafted_rejected),
                        "false_claims": decoy_verdicts,
                        "checks": checks,
                        "passed": all(checks.values())})
        else:
            row.update({"shipped": 0, "rejected": 0, "false_claims": [],
                        "checks": {}, "passed": False})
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
        "E5_scenario_pass_rate": sum(1 for r in results if r["passed"]) / len(results),
        "E6_p95_latency_s": round(p95, 2),
    }
    thresholds = {"E1_citation_rate": 1.0, "E1_citation_support_rate": 1.0,
                  "E2_completion_rate": 0.95,
                  "E5_scenario_pass_rate": 0.90, "E6_p95_latency_s": 300}
    verdicts = {k: (metrics[k] <= v if k.startswith("E6") else metrics[k] >= v)
                for k, v in thresholds.items()}
    # E5 tolerates a failed scenario; a false claim that ships or goes missing
    # must fail the suite whatever the pass rate is.
    unchecked = [r["id"] for r in results if not r["false_claims"] or any(
        v["shipped"] or not v["rejected"] for v in r["false_claims"])]
    guards = {"E1_vacuous_guard": vacuous_guard,
              "false_claim_guard": (
                  "PASS" if not unchecked else
                  f"FAIL: false claims not rejected with a valid reason in {', '.join(unchecked)}")}
    return {"provider": provider, "model": client.model, "suite": suite,
            "expectation_versions": {r["id"]: r["expectations"] for r in results},
            "scenarios": results, "metrics": metrics,
            "thresholds": thresholds, "verdicts": verdicts,
            "claims_total_shipped": total_shipped,
            "guards": guards,
            "failed_scenarios": [r["id"] for r in results if not r["passed"]],
            "all_pass": all(verdicts.values()) and all(g == "PASS" for g in guards.values())}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", default="stub")
    ap.add_argument("--suite", choices=SUITES, default="v1",
                    help="registered expectations to apply (default: the original v1)")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    data = run_suite(args.provider, args.suite)
    overrides = [r["source"] for r in data["scenarios"] if r["expectations"] != "v1"]
    suite_line = (f"Expectation suite: {data['suite']} "
                  f"({'overrides: ' + ', '.join(overrides) if overrides else 'original pre-registration'})")
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "eval_results.json"), "w") as f:
        json.dump(data, f, indent=2)
    lines = [f"# Eval results — provider: {data['provider']} ({data['model']})", "", suite_line, ""]
    for k, v in data["metrics"].items():
        lines.append(f"- {k}: {v} (threshold {data['thresholds'][k]}) — "
                     f"{'PASS' if data['verdicts'][k] else 'FAIL'}")
    for k, v in data["guards"].items():
        lines.append(f"- {k}: {v}")
    lines += ["", "Rejected counts drafted claims. False claims are the registered decoys "
              "the harness adds to every run.", "",
              "| scenario | expectations | shipped | rejected | false claims caught | wall s | result |",
              "|---|---|---|---|---|---|---|"]
    for r in data["scenarios"]:
        caught = sum(v["rejected"] and not v["shipped"] for v in r["false_claims"])
        lines.append(f"| {r['id']} | {r['expectations']} | {r['shipped']} | {r['rejected']} | "
                     f"{caught}/{len(r['false_claims'])} | "
                     f"{r['wall_seconds']} | {'PASS' if r['passed'] else 'FAIL'} |")
    with open(os.path.join(args.out, "eval_results.md"), "w") as f:
        f.write("\n".join(lines) + "\n")
    print(suite_line)
    print(json.dumps({**data["metrics"], **data["guards"]}, indent=2))
    print(f"Failed scenarios: {', '.join(data['failed_scenarios']) or 'none'}")
    print("ALL PASS" if data["all_pass"] else "SOME FAILED")

    return 0 if data["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
