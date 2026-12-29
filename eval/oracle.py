"""Checks the verifier against an answer key it did not write.

The scenario suites re-check shipped claims with the verifier itself, so they
can't show that the verifier is right. Here the truth comes from this file: it
builds seeded variants of the incident ("worlds"), works out from the raw
records which claims are true, and compares that with the verdicts. The only
application code used is the fixture data and the function under test.

  false claims    must all be rejected
  bad citations   true facts citing nothing, a made-up source or one that does
                  not show them. Must all be rejected
  true claims     must all ship, when they cite exactly the required sources
  near misses     numbers slightly off: they may ship, but the report must
                  print the observed number and not the claimed one
  loosely cited   true claims with one source too many or too few. The verifier
                  rejects these by design; the count is that rule's price

Exits 1 if a false or badly cited claim ships, a true one is rejected or a near miss is printed
as claimed.

Usage: python -m eval.oracle [--worlds 100] [--seed 2026] [--out DIR]
"""
from __future__ import annotations

import argparse
import json
import random
import re
from collections import Counter
from pathlib import Path

from app.agents import Claim, verify_all
from app.telemetry import TelemetryService

PAY, SHOP = "payments-api", "checkout-api"
SOURCE = {"pool_active": "metrics:pool", "pool_wait": "metrics:pool", "p99_ms": "metrics:http",
          "error_rate_5xx_pct": "metrics:http", "requests_per_min": "metrics:http",
          "retry_attempts_per_min": "metrics:clients", "checkout_share_pct": "metrics:clients"}
CHAIN = ["events:deploys", "logs:checkout-api", "metrics:clients", "metrics:pool"]
CAUSE = "retry_storm_pool_saturation"
# Only the first two contain the retry storm. Each other world breaks one link.
KINDS = ("as recorded", "rescaled", "pool never fills", "deployed after the retries",
         "backoff configured", "no retry storm")
GROUPS = ("false", "bad citation", "true", "near miss", "loosely cited")
INCIDENT = "02:08"


def _collect() -> dict:
    tools = TelemetryService()
    return dict([tools.get_health(PAY), tools.get_health(SHOP), tools.get_logs(PAY),
                 tools.get_logs(SHOP), tools.get_events(), *tools.get_all_metrics().items()])


def _points(world: dict, metric: str) -> list[dict]:
    return world[SOURCE[metric]]["series"][metric]


def make_world(kind: str, rng: random.Random) -> dict:
    """The recorded incident, changed so that `kind` describes it."""
    world = _collect()
    if kind == "as recorded":
        return world
    for metric in ("retry_attempts_per_min", "p99_ms", "pool_wait"):
        scale = rng.uniform(0.5, 3)
        for point in _points(world, metric):
            point["value"] = round(point["value"] * scale, 1)
    for sample in world["health:payments-api"]:
        sample["status"] = rng.choice((200, 500, 503))
    version = f"v1.{rng.randint(10, 99)}.{rng.randint(0, 9)}"
    world["events:deploys"][0]["msg"] = f"deploy payments-api {version} completed"
    if kind == "pool never fills":
        for point in _points(world, "pool_active"):
            point["value"] = min(point["value"], 33)
    elif kind == "no retry storm":
        for point in _points(world, "retry_attempts_per_min"):
            point["value"] = rng.randint(35, 45)
    elif kind == "deployed after the retries":
        world["events:deploys"][1]["ts"] = "2026-12-03T02:20:00Z"
        for line in world["logs:checkout-api"][:2]:
            line["ts"] = "2026-12-03T02:20:01Z"
    elif kind == "backoff configured":
        line = world["logs:checkout-api"][1]
        line["msg"] = f"retry_policy max_retries=5 backoff_ms={rng.choice((100, 200, 500))}"
    return world


def _observed(world: dict, metric: str) -> tuple[float, float]:
    points = _points(world, metric)
    before = [p["value"] for p in points if p["ts"][11:16] < INCIDENT]
    return sum(before) / len(before), max(p["value"] for p in points if p["ts"][11:16] >= INCIDENT)


def labelled_claims(world: dict, kind: str, rng: random.Random):
    """Yields (group, claim kind, citations, facts) with the group decided here."""
    every_source = sorted(world)

    def true(claim_kind, cited, facts):
        yield "true", claim_kind, cited, facts
        extra = rng.choice([s for s in every_source if s not in cited])
        yield "loosely cited", claim_kind, [*cited, extra], facts
        for bad in ([f"{cited[0]}-backup"], [extra], []):
            yield "bad citation", claim_kind, bad, facts

    def false(claim_kind, cited, facts):
        yield "false", claim_kind, cited, facts

    for metric, source in SOURCE.items():
        start, peak = _observed(world, metric)
        said = {"metric": metric, "from": round(start, 2), "to": peak}
        yield from true("metric_change", [source], said)
        for factor in (rng.uniform(0.05, 0.7), rng.uniform(1.3, 10)):
            yield from false("metric_change", [source], {**said, "to": round(peak * factor, 2)})
        wrong_start = start * rng.uniform(1.5, 5) if start else peak * rng.uniform(0.1, 0.9)
        yield from false("metric_change", [source], {**said, "from": round(wrong_start, 2)})
        yield from false("metric_change", [source], {**said, "from": peak, "to": said["from"]}
                         if peak > 2 * start else {**said, "from": peak * 3})
        near = round(peak * rng.choice((rng.uniform(0.9, 0.98), rng.uniform(1.02, 1.1))), 2)
        if near > start * 1.02:  # still in the right direction, only the size is off
            yield "near miss", "metric_change", [source], {**said, "to": near}

    for event in world["events:deploys"]:
        version = event["msg"].split()[2]
        said = {"service": event["service"], "version": version, "time": event["ts"][11:19]}
        yield from true("deploy", ["events:deploys"], said)
        yield from false("deploy", ["events:deploys"], {**said, "version": version + "1"})
        yield from false("deploy", ["events:deploys"], {**said, "time": "02:1" + said["time"][4:]
                                                        if said["time"][3] != "1" else "02:09:00"})
        yield from false("deploy", ["events:deploys"],
                         {**said, "service": PAY if said["service"] == SHOP else SHOP})

    settings = dict(re.findall(r"(\w+)=(\d+)", world["logs:checkout-api"][1]["msg"]))
    for setting, value in settings.items():
        said = {"service": SHOP, "setting": setting, "value": value}
        yield from true("config", ["logs:checkout-api"], said)
        yield from false("config", ["logs:checkout-api"], {**said, "value": value + "0" if value != "0" else "1"})
        yield from false("config", ["logs:payments-api"], {**said, "service": PAY})

    for service in (PAY, SHOP):
        lines = world[f"logs:{service}"]
        message = rng.choice(lines)["msg"]
        first = min(line["ts"] for line in lines if message in line["msg"])[11:16]
        said = {"service": service, "pattern": message, "from_time": first}
        yield from true("log_pattern", [f"logs:{service}"], said)
        yield from false("log_pattern", [f"logs:{service}"], {**said, "from_time": "02:29"})
        yield from false("log_pattern", [f"logs:{service}"], {**said, "pattern": "out of memory"})

        bad = any(sample["status"] != 200 for sample in world[f"health:{service}"])
        states = ("degraded", "healthy_throughout") if bad else ("healthy_throughout", "degraded")
        yield from true("health", [f"health:{service}"], {"service": service, "status_summary": states[0]})
        yield from false("health", [f"health:{service}"], {"service": service, "status_summary": states[1]})

    if kind in ("as recorded", "rescaled"):
        yield from true("root_cause", CHAIN, {"cause": CAUSE})
        yield "loosely cited", "root_cause", rng.sample(CHAIN, 3), {"cause": CAUSE}
    else:
        yield from false("root_cause", CHAIN, {"cause": CAUSE})
    for cause, source in (("tls_expiry", "logs:payments-api"), ("db_crash", "metrics:pool"),
                          ("traffic_surge", "metrics:http")):
        yield from false("root_cause", [source], {"cause": cause})


def _prints_the_observed_peak(text: str, world: dict, metric: str) -> bool:
    printed = float(re.search(r"incident peak (\S+?)\.$", text).group(1))
    observed = _observed(world, metric)[1]
    return abs(printed - observed) <= 0.001 * max(observed, 1)


def run(worlds: int = 100, seed: int = 2026) -> dict:
    rng = random.Random(seed)
    counts = {group: Counter() for group in GROUPS}
    by_kind, problems = {}, []
    for n in range(worlds):
        kind = KINDS[0] if n == 0 else KINDS[1:][n % (len(KINDS) - 1)]
        world = make_world(kind, rng)
        for i, (group, claim_kind, cited, facts) in enumerate(labelled_claims(world, kind, rng)):
            shipped, _ = verify_all([Claim(f"w{n}-{i}", "A claim.", claim_kind, cited, facts)], world)
            counts[group]["shipped" if shipped else "rejected"] += 1
            if group in ("false", "true"):
                row = by_kind.setdefault(claim_kind, Counter())
                row[group] += 1
                row[f"{group} wrong"] += bool(shipped) == (group == "false")
            wrong = (group in ("false", "bad citation") and shipped or group == "true" and not shipped
                     or claim_kind == "metric_change" and shipped
                     and not _prints_the_observed_peak(shipped[0].text, world, facts["metric"]))
            if wrong:
                problems.append({"world": kind, "group": group, "kind": claim_kind, "citations": cited,
                                 "facts": facts, "shipped": bool(shipped)})
    return {
        "worlds": worlds, "seed": seed,
        "groups": {group: {"claims": sum(c.values()), "shipped": c["shipped"], "rejected": c["rejected"]}
                   for group, c in counts.items()},
        "by_kind": {k: dict(v) for k, v in sorted(by_kind.items())},
        "problems": len(problems), "examples": problems[:10],
        "passed": not problems and all(sum(c.values()) for c in counts.values()),
    }


def markdown(data: dict) -> str:
    notes = {"false": "Must all be rejected",
             "bad citation": "True facts, but uncited, made up or the wrong source. Must all be rejected",
             "true": "Must all ship",
             "near miss": "May ship, printed with the observed number",
             "loosely cited": "True, but rejected by the exact-citation rule"}
    rows = [f"| {group} | {g['claims']:,} | {g['shipped']:,} | {g['rejected']:,} | {notes[group]} |"
            for group, g in data["groups"].items()]
    kinds = [f"| {kind} | {v['false']:,} | {v['false wrong']} | {v['true']:,} | {v['true wrong']} |"
             if "true" in v else f"| {kind} | {v['false']:,} | {v['false wrong']} | 0 | 0 |"
             for kind, v in data["by_kind"].items()]
    return "\n".join([
        "# Verifier against an independent answer key", "",
        f"**{'PASS' if data['passed'] else 'FAIL'}.** The recorded synthetic incident and "
        f"{data['worlds'] - 1} seeded variants of it, seed {data['seed']}. No model calls. Reproduce with `python -m eval.oracle`.", "",
        "The answer key is worked out from the raw records in `eval/oracle.py`. It does not use the "
        "verifier's own checks.", "",
        "| Claims | Tried | Shipped | Rejected | Expected |", "|---|---|---|---|---|", *rows, "",
        "| Kind of claim | False | False that shipped | True | True that were rejected |",
        "|---|---|---|---|---|", *kinds, "",
        "## What this does not show", "",
        "- The variants change one incident's numbers, times, versions, health and causal links. They are "
        "still synthetic and have the same shape, so this is not evidence about real telemetry.",
        "- Claims are generated, not written by a model.",
        "- False peaks are off by at least 30% and false starts by at least 50%. The verifier accepts "
        "smaller errors on purpose: a peak up to 13% low or 15% high, and a start up to 25% low or 33% "
        "high. The report then prints the observed number.",
        "- **Loosely cited** claims are true and still rejected, because a claim has to cite exactly the "
        "sources its kind needs. A live model that cites one extra source loses a true claim.",
        "- The verifier can confirm one root cause, the retry storm. TLS expiry, a database crash and a "
        "traffic surge are always rejected. They are false in every variant here, so this can't show "
        "what would happen if one were true: it would be rejected too.", ""])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--worlds", type=int, default=100)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    data = run(args.worlds, args.seed)
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "oracle.json").write_text(json.dumps(data, indent=2) + "\n")
        (args.out / "oracle.md").write_text(markdown(data))
    print(json.dumps(data, indent=2))
    return 0 if data["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
