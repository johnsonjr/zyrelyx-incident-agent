"""B5 eval harness: runs registered scenarios through the pipeline and measures
E1/E2/E5/E6 against EVAL_PLAN thresholds.

Usage: python -m eval.run_eval --provider stub|openrouter [--suite v1|v2|v3] --out <dir>
Writes eval_results.json + eval_results.md into <dir>.

Suites select which registered expectations apply; see app/scenarios.py. For
paid models use eval/live_run.py, which scores scenarios the same way and keeps
to a budget.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import time

from app import agents
from app.llm import LLMClient, get_client
from app.pipeline import run_incident
from app.scenarios import SUITES, alert_for, incident_for, load_suite
from app.telemetry import collect_all

# Each registered false claim, as the structured claim the verifier must reject. It
# cites every source its kind needs, so only the evidence can be the reason.
DECOYS = {
    "tls certificate expired": ("root_cause", ["logs:payments-api"], {"cause": "tls_expiry"}),
    "payments-db crashed": ("root_cause", ["metrics:pool"], {"cause": "db_crash"}),
    "traffic surge caused the outage": (
        "root_cause", ["metrics:clients", "metrics:http"], {"cause": "traffic_surge"}),
    "retry storm filled the connection pool": (
        "root_cause", ["events:deploys", "logs:checkout-api", "metrics:clients", "metrics:pool"],
        {"cause": "retry_storm_pool_saturation"}),
}
_DECOY_PREFIX = "eval-decoy-"


class RunStopped(Exception):
    """Ends the whole evaluation rather than counting as one failed scenario."""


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


def _cause_checks(expected: dict, report: dict) -> dict:
    """What v3 registers about the root cause and the outcome. Earlier files say
    nothing about either, so for them there is nothing to check."""
    causes = [c["facts"]["cause"] for c in report["claims_shipped"] if c["kind"] == "root_cause"]
    checks = {}
    if "allowed_root_causes" in expected:
        checks["only_allowed_causes_shipped"] = set(causes) <= set(expected["allowed_root_causes"])
    if expected.get("root_cause_required"):
        checks["root_cause_shipped"] = bool(causes)
    if "outcome" in expected:
        checks["outcome_ok"] = report["outcome"] == expected["outcome"]
    return checks


def run_scenario(entry: dict, client: LLMClient, **options) -> tuple[dict, dict | None]:
    """Run one scenario and check it against its registered expectations. Returns
    a result row and the report, or no report if the run failed."""
    scn = entry["scenario"]
    exp = scn["expectations"]
    decoys = _decoy_claims(scn)
    alert, inject, failure_point = alert_for(scn)
    incident = incident_for(scn)
    started = time.monotonic()
    report = error = None
    try:
        report = run_incident(alert, client=client, inject=inject, failure_point=failure_point,
                              extra_claims=decoys, incident=incident, **options)
    except RunStopped:
        raise
    except Exception as e:  # noqa: BLE001 - recorded as a failed run
        error = f"{type(e).__name__}: {e}"
    wall = time.monotonic() - started
    row = {"id": scn["id"], "name": scn["name"], "incident": incident,
           "expectations": entry["version"], "source": entry["source"],
           "wall_seconds": round(wall, 2), "error": error}
    if report is None:
        return {**row, "shipped": 0, "cited": 0, "supported": 0, "rejected": 0, "false_claims": [],
                "checks": {}, "passed": False}, None

    shipped = report["claims_shipped"]
    decoy_verdicts = [_decoy_verdict(d, report) for d in decoys]
    # Collected again here, so it does not depend on which tools the run chose to call.
    supported = _count_supported(shipped, collect_all(incident, alert.get("window")))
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
        "degraded_note_ok": (report["degraded_mode"] is not None) == bool(exp["degraded_note_expected"]),
        "wall_ok": wall <= exp["max_wall_seconds"],
        **_cause_checks(exp, report),
    }
    routing = report["routing_decisions"]
    row.update({"outcome": report["outcome"],
                "shipped": len(shipped), "cited": sum(1 for c in shipped if c["citations"]), "supported": supported,
                "tools": {"suspected_area": routing["suspected_area"],
                          "initial": routing["initial_tools"],
                          "follow_up": [t["tool"] for t in routing["follow_up_tools"]],
                          "skipped": [t["tool"] for t in routing["skipped_tools"]]},
                "rejected": len(drafted_rejections(report)),
                "false_claims": decoy_verdicts,
                "checks": checks,
                "passed": all(checks.values())})
    return row, report


def drafted_rejections(report: dict) -> list[dict]:
    """What the drafter wrote and the verifier rejected, without the decoys."""
    return [r for r in report["claims_rejected"] if not r["claim_id"].startswith(_DECOY_PREFIX)]


def run_suite(provider: str, suite: str = "v1") -> dict:
    client = get_client(provider)
    results = [run_scenario(entry, client)[0] for entry in load_suite(suite)]
    latencies = [r["wall_seconds"] for r in results]
    completed = sum(r["error"] is None for r in results)
    total_shipped, total_cited, total_supported = (
        sum(r[key] for r in results) for key in ("shipped", "cited", "supported"))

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
    later = [r["source"] for r in data["scenarios"] if r["expectations"] != "v1"]
    suite_line = (f"Expectation suite: {data['suite']} "
                  f"({'the original pre-registration, with ' + ', '.join(later) if later else 'original pre-registration'})")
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
              "| scenario | incident | expectations | outcome | shipped | rejected | false claims caught | wall s | result |",
              "|---|---|---|---|---|---|---|---|---|"]
    for r in data["scenarios"]:
        caught = sum(v["rejected"] and not v["shipped"] for v in r["false_claims"])
        lines.append(f"| {r['id']} | {r['incident']} | {r['expectations']} | {r.get('outcome', 'failed')} | "
                     f"{r['shipped']} | {r['rejected']} | "
                     f"{caught}/{len(r['false_claims'])} | "
                     f"{r['wall_seconds']} | {'PASS' if r['passed'] else 'FAIL'} |")
    with open(os.path.join(args.out, "eval_results.md"), "w") as f:
        f.write("\n".join(lines) + "\n")
    print(suite_line)
    print(json.dumps({**data["metrics"], **data["guards"]}, indent=2))
    print(f"Failed scenarios: {', '.join(data['failed_scenarios']) or 'none'}")
    print("ALL THRESHOLDS MET" if data["all_pass"] else "BELOW THRESHOLD")

    return 0 if data["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
