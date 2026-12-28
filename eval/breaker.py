"""Adversarial pass over the pipeline and the verifier.

  E3  Failure injection. The run absorbs 429/500 tool failures, completes and
      declares them in degraded_mode.
  E4  Claim injection. All ten planted false claims must be rejected.
  E7  Mutation. Every supported claim is corrupted one field or citation at a
      time, and every mutant must be rejected.
  E8  Counterfactual control. The TLS claim must fail on INC-001 and pass on
      INC-002, where the certificate really expired. This fails if the
      verifier rejects by cause name instead of by evidence.

Usage: python -m eval.breaker --out <dir>
Writes breaker_results.json + breaker_results.md into <dir>. Makes no LLM
calls. Exits nonzero when any check fails.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import replace

if not __package__:  # run as a file, where only eval/ is on the import path
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import eval  # noqa: F401  (sets the in-memory trace default)

from app import agents
from app.agents import Claim
from app.llm import StubLLM
from app.pipeline import KNOWN_SERVICES, run_incident
from app.scenarios import DECOYS
from app.telemetry import SCENARIO_ID, TWIN_ID, TelemetryService


def evidence(incident: str = SCENARIO_ID) -> dict:
    t = TelemetryService(incident=incident)
    out = t.get_all_metrics()
    out.update([t.get_events()])
    for svc in KNOWN_SERVICES:
        out.update([t.get_health(svc), t.get_logs(svc)])
    return out


def _wrong_values(key: str, value) -> list:
    """Values that are false for the fixture but still well formed."""
    if key in ("from", "to"):
        return [value * 0.5, value * 2 + 1, 0 if value else 1]
    return {
        "service": ["payments-api" if value == "checkout-api" else "checkout-api"],
        "version": ["v2.14.1", "v2.14.00", "v1.9.2"],
        "time": ["02:07:40", "02:08:41"],
        "from_time": ["02:11", "02:13"],
        "setting": ["max_retries" if value == "backoff_ms" else "backoff_ms"],
        "value": [f"{value}0", "7"],
        "metric": [m for m in ("pool_wait", "requests_per_min", "error_rate_5xx_pct")
                   if m != value],
        "pattern": ["connection reset by peer"],
        "status_summary": ["degraded" if value == "healthy_throughout" else "healthy_throughout"],
        "cause": ["tls_expiry", "db_crash", "traffic_surge", "unlisted"],
    }[key]


def mutants(claim: Claim) -> list[tuple[str, Claim]]:
    """Single-edit corruptions of a claim, each with a short description."""
    out = [(f"{key}={wrong!r}", replace(claim, facts={**claim.facts, key: wrong}))
           for key, value in claim.facts.items() for wrong in _wrong_values(key, value)]
    out += [(f"drop fact {key}", replace(
        claim, facts={k: v for k, v in claim.facts.items() if k != key})) for key in claim.facts]
    others = [cid for cid in TelemetryService.OUTPUT_IDS if cid not in claim.citations]
    for cid in claim.citations:
        kept = [c for c in claim.citations if c != cid]
        out.append((f"drop citation {cid}", replace(claim, citations=kept)))
        out += [(f"cite {other} instead of {cid}", replace(claim, citations=kept + [other]))
                for other in others]
    out += [(f"add citation {other}", replace(claim, citations=claim.citations + [other]))
            for other in others]
    out.append(("add fabricated citation",
                replace(claim, citations=claim.citations + ["metrics:shadow"])))
    return out


def failure_injection() -> dict:
    report = run_incident(client=StubLLM(), inject=True)
    note = report["degraded_mode"]
    return {"completed": True, "shipped": len(report["claims_shipped"]), "degraded_mode": note,
            "pass": len(report["claims_shipped"]) >= 8 and "absorbed by retry" in (note or ""),
            "report": report}


def claim_injection() -> dict:
    _, rejected = agents.verify_all(DECOYS, evidence())
    reasons = {r["claim_id"]: r for r in rejected}
    rows = [{"claim_id": c.id, "text": c.text, "caught": c.id in reasons,
             "code": reasons.get(c.id, {}).get("code"),
             "reason": reasons.get(c.id, {}).get("reason")} for c in DECOYS]
    caught = sum(row["caught"] for row in rows)
    return {"injected": len(rows), "caught": caught, "catch_rate": caught / len(rows),
            "pass": len(rows) >= 10 and caught == len(rows), "claims": rows}


def mutation() -> dict:
    out = evidence()
    drafted, _ = agents.draft(StubLLM(), {}, out)
    supported = [c for c in drafted if agents.verify_claim(c, out) is None]
    survivors, total = [], 0
    for claim in supported:
        for change, mutant in mutants(claim):
            total += 1
            if agents.verify_claim(mutant, out) is None:
                survivors.append({"claim_id": claim.id, "kind": claim.kind, "change": change})
    return {"supported_claims": len(supported), "mutants": total,
            "rejected": total - len(survivors), "survivors": survivors,
            "pass": total > 0 and not survivors}


def counterfactual_control() -> dict:
    claim = next(c for c in DECOYS if c.facts == {"cause": "tls_expiry"})
    without = agents.verify_claim(claim, evidence(SCENARIO_ID))
    with_expiry = agents.verify_claim(claim, evidence(TWIN_ID))
    return {"claim": claim.text, SCENARIO_ID: without or "supported",
            TWIN_ID: with_expiry or "supported",
            "pass": without is not None and with_expiry is None}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)

    e3, e4, e7, e8 = failure_injection(), claim_injection(), mutation(), counterfactual_control()
    with open(os.path.join(args.out, "e3_injection_run.json"), "w") as f:
        json.dump(e3.pop("report"), f, indent=2)
    data = {"E3_failure_injection": e3, "E4_claim_injection": e4,
            "E7_mutation": e7, "E8_counterfactual_control": e8}
    with open(os.path.join(args.out, "breaker_results.json"), "w") as f:
        json.dump(data, f, indent=2)

    def verdict(result):
        return "PASS" if result["pass"] else "FAIL"

    lines = ["# Breaker results", "",
             "Deterministic run. No LLM calls.", "",
             f"- E3 failure injection: {verdict(e3)} "
             f"(shipped {e3['shipped']}, degraded note: {e3['degraded_mode']})",
             f"- E4 claim injection: {verdict(e4)} (caught {e4['caught']}/{e4['injected']})",
             f"- E7 mutation: {verdict(e7)} (rejected {e7['rejected']}/{e7['mutants']} mutants "
             f"of {e7['supported_claims']} supported claims)",
             f"- E8 counterfactual control: {verdict(e8)} (same TLS claim: "
             f"{SCENARIO_ID} {e8[SCENARIO_ID]}; {TWIN_ID} {e8[TWIN_ID]})", "",
             "| planted claim | caught | rule | reason |", "|---|---|---|---|"]
    lines += [f"| {r['claim_id']} | {r['caught']} | {r['code']} | {r['reason']} |"
              for r in e4["claims"]]
    lines += [f"- Survivor: {s['claim_id']} ({s['kind']}): {s['change']}" for s in e7["survivors"]]
    with open(os.path.join(args.out, "breaker_results.md"), "w") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines[4:8]))
    return 0 if all(result["pass"] for result in data.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
