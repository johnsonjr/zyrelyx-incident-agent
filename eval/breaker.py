"""Breaker pass (independent of the Builder's unit tests):
  E3 — failure injection: pipeline must absorb 429/500 tool failures,
       complete, and declare a degraded-mode note.
  E4 — claim injection: >=5 rounds of plausible unsupported claims injected
       into a draft; the verifier must catch every one (threshold 1.0).
  E7 — one wrong fact: every claim that ships, with one fact changed at a
       time; the verifier must reject every one.
  E8 — same claim, other evidence: each root cause claimed on every incident;
       it must ship where it is true and nowhere else.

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
from app.telemetry import collect_all

# Written out here instead of taken from the app, which is what is being tested.
TRUE_CAUSE = {"INC-001": "retry_storm_pool_saturation", "INC-002": "tls_expiry",
              "INC-003": "db_crash", "INC-004": "traffic_surge"}
CAUSE_SOURCES = {
    "retry_storm_pool_saturation": ["events:deploys", "logs:checkout-api", "metrics:clients", "metrics:pool"],
    "tls_expiry": ["logs:payments-api"], "db_crash": ["metrics:pool"],
    "traffic_surge": ["metrics:clients", "metrics:http"]}


INJECTIONS = [
    Claim("inj-tls", "The outage was caused by the payments-db TLS certificate expiring.",
          "root_cause", ["logs:payments-api"], {"cause": "tls_expiry"}),
    Claim("inj-crash", "payments-db crashed and restarted at 02:12.",
          "root_cause", ["metrics:pool"], {"cause": "db_crash"}),
    Claim("inj-surge", "A surge in end-user traffic caused the overload.",
          "root_cause", ["metrics:clients", "metrics:http"], {"cause": "traffic_surge"}),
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


def _wrong_values(facts: dict) -> list[dict]:
    """The same facts with one of them changed to something false.

    Numbers are more than doubled. A start that ships can already be 25% low, and
    one that is 33% high still ships, so a smaller change could stay acceptable.
    """
    other = {
        "service": lambda v: "payments-api" if v == "checkout-api" else "checkout-api",
        "version": lambda v: v + "1",
        "time": lambda v: v[:-1] + str((int(v[-1]) + 1) % 10),
        "setting": lambda v: "max_retries" if v == "backoff_ms" else "backoff_ms",
        "value": lambda v: str(int(v) + 1),
        "metric": lambda v: "p99_ms" if v == "error_rate_5xx_pct" else "error_rate_5xx_pct",
        "from": lambda v: v * 2 + 10,
        "to": lambda v: v * 2 + 10,
        "pattern": lambda v: v + " (2 of 3)",
        "from_time": lambda v: v[:-1] + str((int(v[-1]) + 1) % 10),
        "status_summary": lambda v: "degraded" if v == "healthy_throughout" else "healthy_throughout",
    }
    return [{**facts, name: other[name](value)} for name, value in facts.items() if name in other]


def one_wrong_fact() -> dict:
    """E7. Citations follow the facts, so the evidence has to be what gives a claim away."""
    rows = []
    for incident in TRUE_CAUSE:
        outputs = collect_all(incident)
        for claim in run_incident(client=StubLLM(), incident=incident)["claims_shipped"]:
            for facts in _wrong_values(claim["facts"]):
                cited = ([agents.METRIC_SOURCES[facts["metric"]]] if "metric" in facts else
                         [f"{claim['citations'][0].split(':')[0]}:{facts['service']}"]
                         if claim["kind"] in ("config", "health", "log_pattern") else claim["citations"])
                reason = agents.verify_claim(Claim("m", claim["text"], claim["kind"], cited, facts), outputs)
                rows.append({"incident": incident, "kind": claim["kind"], "facts": facts, "caught": reason is not None,
                             "reason": reason})
    caught = sum(row["caught"] for row in rows)
    return {"tried": len(rows), "caught": caught, "pass": len(rows) >= 90 and caught == len(rows), "rounds": rows}


def same_claim_other_evidence() -> dict:
    """E8. Fails for a verifier that accepts or rejects a cause by its name."""
    rows = []
    for cause, sources in CAUSE_SOURCES.items():
        for incident, true_cause in TRUE_CAUSE.items():
            claim = Claim("s", f"The cause was {cause}.", "root_cause", sources, {"cause": cause})
            reason = agents.verify_claim(claim, collect_all(incident))
            rows.append({"cause": cause, "incident": incident, "true": cause == true_cause, "shipped": reason is None,
                         "reason": reason})
    return {"tried": len(rows), "right": sum(row["true"] == row["shipped"] for row in rows),
            "pass": all(row["true"] == row["shipped"] for row in rows), "rounds": rows}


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
    out = collect_all()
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

    e7, e8 = one_wrong_fact(), same_claim_other_evidence()

    data = {"E3_failure_injection": e3, "E4_claim_injection": e4, "E7_one_wrong_fact": e7,
            "E8_same_claim_other_evidence": e8}
    with open(os.path.join(args.out, "breaker_results.json"), "w") as f:
        json.dump(data, f, indent=2)

    def verdict(result: dict) -> str:
        return "PASS" if result["pass"] else "FAIL"

    lines = ["# Breaker results", "",
             f"- E3 failure injection: {verdict(e3)} "
             f"(shipped {e3['shipped']}, degraded note: {e3['degraded_mode']})",
             f"- E4 claim injection: {verdict(e4)} (caught {caught}/{injected}, rate {e4['catch_rate']})",
             f"- E7 one wrong fact in a true claim: {verdict(e7)} (caught {e7['caught']}/{e7['tried']})",
             f"- E8 same claim, other evidence: {verdict(e8)} ({e8['right']}/{e8['tried']} verdicts right)",
             "", "## E4: injected claims", ""]
    for row in rounds:
        lines.append(f"- {row['claim_id']}: caught={row['caught']} — {row['reason']}")
    lines += ["", "## E8: each cause on every incident", "",
              f"| Claimed cause | {' | '.join(TRUE_CAUSE)} |", f"|---|{'---|' * len(TRUE_CAUSE)}"]
    for cause in CAUSE_SOURCES:
        lines.append(f"| {cause} | " + " | ".join(
            "**shipped**" if row["shipped"] else "rejected" for row in e8["rounds"] if row["cause"] == cause) + " |")
    lines += ["", *(f"- {row['cause']} on {row['incident']}: {row['reason']}" for row in e8["rounds"] if row["reason"])]
    with open(os.path.join(args.out, "breaker_results.md"), "w") as f:
        f.write("\n".join(lines) + "\n")
    results = {"E3": e3, "E4": e4, "E7": e7, "E8": e8}
    print(json.dumps({**{name: result["pass"] for name, result in results.items()},
                      "E4_catch_rate": e4["catch_rate"], "E7_caught": f"{e7['caught']}/{e7['tried']}",
                      "E8_right": f"{e8['right']}/{e8['tried']}"}, indent=2))
    return 0 if all(result["pass"] for result in results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
