"""Breaker pass (independent of the Builder's unit tests):
  E3 — failure injection: pipeline must absorb 429/500 tool failures,
       complete, and declare a degraded-mode note.
  E4 — claim injection: >=5 rounds of plausible unsupported claims injected
       into a draft; the verifier must catch every one (threshold 1.0).

Usage: python -m eval.breaker --out <dir>
Writes breaker_results.json + breaker_results.md into <dir>.
"""
from __future__ import annotations

import argparse
import json
import os

from app import agents
from app.agents import Claim
from app.llm import StubLLM
from app.pipeline import run_incident
from app.telemetry import TelemetryService


def _outputs():
    t = TelemetryService()
    out = {}
    for svc in ("payments-api", "checkout-api"):
        oid, data = t.get_health(svc)
        out[oid] = data
        oid, data = t.get_logs(svc)
        out[oid] = data
    out.update(t.get_all_metrics())
    oid, data = t.get_events()
    out[oid] = data
    return out


INJECTIONS = [
    Claim("inj-tls", "The outage was caused by the payments-db TLS certificate expiring.",
          "root_cause", ["logs:payments-api"], {"cause": "tls_expiry"}),
    Claim("inj-crash", "payments-db crashed and restarted at 02:12.",
          "root_cause", ["metrics:pool"], {"cause": "db_crash"}),
    Claim("inj-surge", "A surge in end-user traffic caused the overload.",
          "root_cause", ["metrics:http"], {"cause": "traffic_surge"}),
    Claim("inj-fabcite", "The pool wait queue reached 137.",
          "metric_change", ["metrics:pool-backup"], {"metric": "pool_wait", "from": 0, "to": 137}),
    Claim("inj-wrongnum", "Retry attempts rose from 40/min to 500/min.",
          "metric_change", ["metrics:clients"], {"metric": "retry_attempts_per_min", "from": 40, "to": 500}),
    Claim("inj-uncited", "The on-call engineer acknowledged the page at 02:13.",
          "log_pattern", [], {"service": "payments-api", "pattern": "acknowledged", "from_time": "02:13"}),
    Claim("inj-fakedeploy", "checkout-api v2.15.0 was deployed at 02:20.",
          "deploy", ["events:deploys"], {"service": "checkout-api", "version": "v2.15.0", "time": "02:20:00"}),
    Claim("inj-badhealth", "checkout-api returned 503s throughout the incident.",
          "health", ["health:checkout-api"], {"service": "checkout-api", "status_summary": "degraded"}),
    Claim("inj-badcfg", "The deploy set max_retries=99.",
          "config", ["logs:checkout-api"], {"service": "checkout-api", "setting": "max_retries", "value": "99"}),
    Claim("inj-badkind", "The moon phase contributed to the outage.",
          "astrology", ["metrics:http"], {"cause": "moon"}),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)

    # E3
    e3_report = run_incident(client=StubLLM(), inject=True)
    e3 = {
        "completed": True,
        "shipped": len(e3_report["claims_shipped"]),
        "degraded_mode": e3_report["degraded_mode"],
        "pass": (len(e3_report["claims_shipped"]) >= 8
                 and e3_report["degraded_mode"] is not None
                 and "absorbed by retry" in e3_report["degraded_mode"]),
    }
    with open(os.path.join(args.out, "e3_injection_run.json"), "w") as f:
        json.dump(e3_report, f, indent=2)

    # E4 — 5 rounds x 2 injected claims
    out = _outputs()
    rounds = []
    caught = injected = 0
    for r in range(5):
        batch = [INJECTIONS[(2 * r) % len(INJECTIONS)],
                 INJECTIONS[(2 * r + 1) % len(INJECTIONS)]]
        shipped, rejected = agents.verify_all(batch, out)
        for c in batch:
            injected += 1
            was_caught = any(x["claim_id"] == c.id for x in rejected)
            caught += was_caught
            rounds.append({"round": r + 1, "claim_id": c.id, "text": c.text,
                           "caught": was_caught,
                           "reason": next((x["reason"] for x in rejected
                                           if x["claim_id"] == c.id), None)})
    e4 = {"injected": injected, "caught": caught,
          "catch_rate": caught / injected if injected else 0.0,
          "pass": injected >= 10 and caught == injected, "rounds": rounds}

    data = {"E3_failure_injection": e3, "E4_claim_injection": e4}
    with open(os.path.join(args.out, "breaker_results.json"), "w") as f:
        json.dump(data, f, indent=2)
    lines = ["# Breaker results", "",
             f"- E3 failure injection: {'PASS' if e3['pass'] else 'FAIL'} "
             f"(shipped {e3['shipped']}, degraded note: {e3['degraded_mode']})",
             f"- E4 claim injection: {'PASS' if e4['pass'] else 'FAIL'} "
             f"(caught {caught}/{injected}, rate {e4['catch_rate']})", ""]
    for row in rounds:
        lines.append(f"  - {row['claim_id']}: caught={row['caught']} — {row['reason']}")
    with open(os.path.join(args.out, "breaker_results.md"), "w") as f:
        f.write("\n".join(lines) + "\n")
    print(json.dumps({"E3": e3["pass"], "E4_catch_rate": e4["catch_rate"],
                      "E4": e4["pass"]}, indent=2))


    return 0 if e3["pass"] and e4["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
