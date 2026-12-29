"""Checks the verifier against an answer key it did not write.

The scenario suites re-check shipped claims with the verifier itself, so they
can't show that the verifier is right. Here the truth comes from this file: it
builds seeded variants of the four incidents ("worlds"), works out from the raw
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

All four root causes are claimed in every world, and each one is true in some
worlds and false in others. So a verifier that goes by the name of a cause fails.
In some worlds readings are missing. Where that leaves a cause open, claiming it
counts as false. Where it changes nothing, the cause still has to ship.

Exits 1 if a false or badly cited claim ships, a true one is rejected or a near miss is printed
as claimed.

Usage: python -m eval.oracle [--worlds 200] [--seed 2026] [--out DIR]
"""
from __future__ import annotations

import argparse
import json
import random
import re
from collections import Counter
from pathlib import Path

from app.agents import Claim, verify_all
from app.telemetry import collect_all

PAY, SHOP = "payments-api", "checkout-api"
SOURCE = {"pool_active": "metrics:pool", "pool_wait": "metrics:pool", "p99_ms": "metrics:http",
          "error_rate_5xx_pct": "metrics:http", "requests_per_min": "metrics:http",
          "retry_attempts_per_min": "metrics:clients", "checkout_share_pct": "metrics:clients"}
ALERT_LIMIT = {"error_rate_5xx_pct": 1, "p99_ms": 500, "pool_wait": 0, "retry_attempts_per_min": 100}
STORM, TLS, CRASH, SURGE = "retry_storm_pool_saturation", "tls_expiry", "db_crash", "traffic_surge"
CAUSES = {
    STORM: ["events:deploys", "logs:checkout-api", "metrics:clients", "metrics:pool"],
    TLS: ["logs:payments-api"],
    CRASH: ["metrics:pool"],
    SURGE: ["metrics:clients", "metrics:http"],
}
GROUPS = ("false", "bad citation", "true", "near miss", "loosely cited")
INCIDENT = "02:08"


def _points(world: dict, metric: str) -> list[dict]:
    return world[SOURCE[metric]]["series"][metric]


def _scale(world: dict, rng: random.Random, start: str = "", **ranges: tuple[float, float]) -> None:
    """Multiply each named series, from `start` on, by one number from its range."""
    for metric, (low, high) in ranges.items():
        factor = rng.uniform(low, high)
        for point in _points(world, metric):
            if point["ts"][11:16] >= start:
                point["value"] = round(point["value"] * factor, 1)


def _set(world: dict, metric: str, first: str, last: str, value) -> None:
    for point in _points(world, metric):
        if first <= point["ts"][11:16] <= last:
            point["value"] = value(point["value"]) if callable(value) else value


def _reword(world: dict, source: str, old: str, new: str | None) -> None:
    """Replace `old` in every line that has it, or drop those lines."""
    lines = world[source]
    assert any(old in line["msg"] for line in lines), old
    world[source] = [{**line, "msg": line["msg"].replace(old, new or "")} for line in lines
                     if new is not None or old not in line["msg"]]


def _lose(world: dict, metric: str, minutes) -> None:
    """Readings that never arrived."""
    points = _points(world, metric)
    points[:] = [point for point in points if int(point["ts"][14:16]) not in minutes]


def _lose_some(world: dict, rng: random.Random) -> None:
    """Lose readings only where nothing changes: before 02:07 and, except for the
    retries that a surge is compared with, after 02:16."""
    for metric in SOURCE:
        quiet = range(7) if metric == "retry_attempts_per_min" else (*range(7), *range(17, 31))
        _lose(world, metric, rng.sample(quiet, rng.randint(1, len(quiet) - 1)))


def _vary_storm(world, rng):
    _scale(world, rng, retry_attempts_per_min=(0.5, 3), p99_ms=(0.5, 3), pool_wait=(0.5, 3))


def _pool_never_fills(world, rng):
    _set(world, "pool_active", "02:00", "02:30", lambda value: min(value, 33))


def _nothing_was_deployed(world, rng):
    world["events:deploys"] = [event for event in world["events:deploys"] if event["service"] != SHOP]


def _deployed_after_the_retries(world, rng):
    world["events:deploys"][1]["ts"] = "2026-12-03T02:20:00Z"
    for line in world["logs:checkout-api"][:2]:
        line["ts"] = "2026-12-03T02:20:01Z"


def _backoff_configured(world, rng):
    _reword(world, "logs:checkout-api", "backoff_ms=0", f"backoff_ms={rng.choice((100, 200, 500))}")


def _no_retry_storm(world, rng):
    for point in _points(world, "retry_attempts_per_min"):
        point["value"] = rng.randint(35, 45)


def _retries_lost_around_the_deploy(world, rng):
    _lose(world, "retry_attempts_per_min", range(rng.randint(4, 7), 8))


def _pool_lost_as_retries_rose(world, rng):
    _lose(world, "pool_active", range(rng.randint(4, 8), 11))


def _vary_expiry(world, rng):
    _scale(world, rng, p99_ms=(0.5, 3), retry_attempts_per_min=(0.5, 3), error_rate_5xx_pct=(0.5, 1.5))
    # Either line alone says when the certificate expired.
    if gone := rng.choice((None, " expired", " expires in 20 minutes")):
        world["logs:payments-api"] = [line for line in world["logs:payments-api"]
                                      if f"certificate for payments-db{gone}" not in line["msg"]]


def _expired_after_the_errors(world, rng):
    later = rng.randint(1, 9)
    lines = [line for line in world["logs:payments-api"] if "certificate for payments-db" not in line["msg"]]
    world["logs:payments-api"] = [
        {"ts": "2026-12-03T01:52:00Z", "service": PAY, "level": "WARN",
         "msg": f"TLS certificate for payments-db expires in {20 + later} minutes"}, *lines]


def _handshake_failed_otherwise(world, rng):
    _reword(world, "logs:payments-api", "failed: certificate expired",
            rng.choice(("failed: unknown authority", "failed: protocol version not supported")))


def _something_failed_first(world, rng):
    lines = world["logs:payments-api"]
    lines.append({"ts": f"2026-12-03T02:{rng.choice(('09', '10', '11'))}:30Z", "service": PAY, "level": "ERROR",
                  "msg": rng.choice(("disk full", "connection to payments-db refused", "out of memory"))})
    lines.sort(key=lambda line: line["ts"])


def _outage(world, minutes: int) -> None:
    """payments-db silent and without connections for this long, from 02:12."""
    gone = {f"02:{12 + minute}" for minute in range(minutes)}
    pool = world["metrics:pool"]["series"]
    recorded = {point["ts"]: point["value"] for point in pool["db_cpu_pct"]}
    pool["db_cpu_pct"] = [{"ts": point["ts"], "value": recorded.get(point["ts"], 35)} for point in pool["pool_active"]
                          if point["ts"][11:16] not in gone]
    for point in pool["pool_active"]:
        point["value"] = 0 if point["ts"][11:16] in gone else point["value"] or 12


def _vary_crash(world, rng):
    _outage(world, rng.randint(3, 9))
    _scale(world, rng, pool_active=(0.6, 2.5), p99_ms=(0.5, 3), error_rate_5xx_pct=(0.5, 1))


def _only_the_readings_stopped(world, rng):
    for point in _points(world, "pool_active"):
        point["value"] = point["value"] or rng.randint(9, 15)


def _only_the_connections_dropped(world, rng):
    pool = world["metrics:pool"]["series"]
    recorded = {point["ts"]: point["value"] for point in pool["db_cpu_pct"]}
    pool["db_cpu_pct"] = [{"ts": point["ts"], "value": recorded.get(point["ts"], 4)} for point in pool["pool_active"]]


def _pool_was_full_first(world, rng):
    _set(world, "pool_active", "02:09", "02:11", 40)
    _set(world, "pool_wait", "02:09", "02:11", rng.randint(5, 90))


def _one_missed_reading(world, rng):
    _outage(world, 1)


def _the_database_answered_in_between(world, rng):
    """It misses every other minute, and the pool's readings miss the ones between."""
    _outage(world, rng.choice((5, 7, 9)))
    pool = world["metrics:pool"]["series"]
    silent = {p["ts"] for p in pool["pool_active"]} - {p["ts"] for p in pool["db_cpu_pct"]}
    between = [ts for ts in sorted(silent) if int(ts[14:16]) % 2]
    _lose(world, "pool_active", {int(ts[14:16]) for ts in between})
    pool["db_cpu_pct"] = sorted([*pool["db_cpu_pct"], *({"ts": ts, "value": 35} for ts in between)],
                                key=lambda point: point["ts"])


def _readings_lost_before_it_stopped(world, rng):
    for metric in rng.choice((("pool_active",), ("pool_wait",), ("pool_active", "pool_wait"))):
        _lose(world, metric, range(rng.randint(4, 11), 12))


def _vary_surge(world, rng):
    _scale(world, rng, INCIDENT, requests_per_min=(0.8, 1.5))
    _scale(world, rng, p99_ms=(0.7, 1.5), retry_attempts_per_min=(0.5, 1.5), error_rate_5xx_pct=(0.5, 1.5))


def _requests_rise_after_the_errors(world, rng):
    _set(world, "requests_per_min", INCIDENT, "02:13", lambda value: rng.randint(1180, 1220))


def _extra_requests_are_retries(world, rng):
    requests = {point["ts"]: point["value"] for point in _points(world, "requests_per_min")}
    for point in _points(world, "retry_attempts_per_min"):
        if point["ts"][11:16] >= INCIDENT:
            point["value"] = round((requests[point["ts"]] - 1200) * rng.uniform(0.8, 1), 1)


def _requests_rise_by_a_third(world, rng):
    _set(world, "requests_per_min", INCIDENT, "02:30", lambda value: rng.randint(1500, 1680))


def _one_busy_minute(world, rng):
    busy = f"02:{rng.randint(8, 11):02d}"
    for point in _points(world, "requests_per_min"):
        if point["ts"][11:16] >= INCIDENT:
            point["value"] = rng.randint(3000, 4500) if point["ts"][11:16] == busy else rng.randint(1180, 1220)


def _never_busy_in_a_row(world, rng):
    """Every reading from 02:08 on is far above normal, but they are minutes apart."""
    _set(world, "requests_per_min", INCIDENT, "02:30", lambda value: rng.randint(3000, 4500))
    _lose(world, "requests_per_min", set(range(8, 31)) - set(range(8, 31, rng.choice((2, 3, 7)))))


def _symptoms_lost_as_requests_rose(world, rng):
    for metric in rng.choice((("p99_ms",), ("error_rate_5xx_pct",), ("p99_ms", "error_rate_5xx_pct"))):
        _lose(world, metric, range(rng.randint(4, 7), 13))


# For each incident: the cause that is true, how to vary it and keep that true, and
# the ways to break it. A broken world does not establish any of the four causes.
INCIDENTS = {
    "INC-001": (STORM, _vary_storm, {
        "pool never fills": _pool_never_fills, "nothing was deployed": _nothing_was_deployed,
        "deployed after the retries": _deployed_after_the_retries,
        "backoff configured": _backoff_configured, "no retry storm": _no_retry_storm,
        "retry readings lost around the deploy": _retries_lost_around_the_deploy,
        "pool readings lost as retries rose": _pool_lost_as_retries_rose}),
    "INC-002": (TLS, _vary_expiry, {
        "expired after the errors": _expired_after_the_errors,
        "handshake failed for another reason": _handshake_failed_otherwise,
        "something else failed first": _something_failed_first}),
    "INC-003": (CRASH, _vary_crash, {
        "only the readings stopped": _only_the_readings_stopped,
        "only the connections dropped": _only_the_connections_dropped,
        "the pool was full first": _pool_was_full_first, "one missed reading": _one_missed_reading,
        "the database answered in between": _the_database_answered_in_between,
        "pool readings lost right before it stopped": _readings_lost_before_it_stopped}),
    "INC-004": (SURGE, _vary_surge, {
        "requests rise after the errors": _requests_rise_after_the_errors,
        "the extra requests are retries": _extra_requests_are_retries,
        "requests rise by a third": _requests_rise_by_a_third, "one busy minute": _one_busy_minute,
        "busy readings never in a row": _never_busy_in_a_row,
        "latency or errors lost as requests rose": _symptoms_lost_as_requests_rose}),
}
STILL_TRUE = ("rescaled", "some readings lost")
RECORDED = [(incident, "as recorded") for incident in INCIDENTS]
VARIED = [(incident, kind) for incident, (_, _, broken) in INCIDENTS.items() for kind in (*STILL_TRUE, *broken)]


def make_world(incident: str, kind: str, rng: random.Random) -> tuple[dict, str | None]:
    """A recorded incident, changed so that `kind` describes it, and the cause
    that its readings establish."""
    world = collect_all(incident)
    cause, vary, broken = INCIDENTS[incident]
    if kind == "as recorded":
        return world, cause
    vary(world, rng)
    for sample in world["health:payments-api"]:
        sample["status"] = rng.choice((200, 500, 503))
    world["events:deploys"][0]["msg"] = f"deploy payments-api v1.{rng.randint(10, 99)}.{rng.randint(0, 9)} completed"
    if kind in broken:
        broken[kind](world, rng)
        return world, None
    if kind == "some readings lost":
        _lose_some(world, rng)
    return world, cause


def _observed(world: dict, metric: str) -> tuple[float, float]:
    points = _points(world, metric)
    before = [p["value"] for p in points if p["ts"][11:16] < INCIDENT]
    return sum(before) / len(before), max(p["value"] for p in points if p["ts"][11:16] >= INCIDENT)


def labelled_claims(world: dict, true_cause: str | None, rng: random.Random):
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
        if not peak:  # a queue that never formed
            yield from false("metric_change", [source], {**said, "to": rng.randint(5, 200)})
            yield from false("metric_change", [source], {**said, "from": rng.randint(5, 200)})
            continue
        for factor in (rng.uniform(0.05, 0.7), rng.uniform(1.3, 10)):
            yield from false("metric_change", [source], {**said, "to": round(peak * factor, 2)})
        wrong_start = start * rng.uniform(1.5, 5) if start else peak * rng.uniform(0.1, 0.9)
        yield from false("metric_change", [source], {**said, "from": round(wrong_start, 2)})
        yield from false("metric_change", [source], {**said, "from": peak, "to": said["from"]}
                         if peak > 2 * start else {**said, "from": peak * 3})
        near = round(peak * rng.choice((rng.uniform(0.9, 0.98), rng.uniform(1.02, 1.1))), 2)
        if near > start * 1.02:  # still in the right direction, only the size is off
            yield "near miss", "metric_change", [source], {**said, "to": near}

    for metric, limit in ALERT_LIMIT.items():
        within = max(point["value"] for point in _points(world, metric)) <= limit
        yield from (true if within else false)("within_limit", [SOURCE[metric]], {"metric": metric})

    for event in world["events:deploys"]:
        version = event["msg"].split()[2]
        said = {"service": event["service"], "version": version, "time": event["ts"][11:19]}
        yield from true("deploy", ["events:deploys"], said)
        yield from false("deploy", ["events:deploys"], {**said, "version": version + "1"})
        yield from false("deploy", ["events:deploys"], {**said, "time": "02:1" + said["time"][4:]
                                                        if said["time"][3] != "1" else "02:09:00"})
        yield from false("deploy", ["events:deploys"],
                         {**said, "service": PAY if said["service"] == SHOP else SHOP})

    policy = next((line["msg"] for line in world["logs:checkout-api"] if "retry_policy" in line["msg"]), "")
    settings = dict(re.findall(r"(\w+)=(\d+)", policy))
    for setting, value in settings.items():
        said = {"service": SHOP, "setting": setting, "value": value}
        yield from true("config", ["logs:checkout-api"], said)
        yield from false("config", ["logs:checkout-api"], {**said, "value": value + "0" if value != "0" else "1"})
        yield from false("config", ["logs:payments-api"], {**said, "service": PAY})
    if not settings:  # nothing was logged, so any value is made up
        for setting in ("max_retries", "backoff_ms"):
            yield from false("config", ["logs:checkout-api"],
                             {"service": SHOP, "setting": setting, "value": str(rng.choice((0, 2, 5, 200)))})

    for service in (PAY, SHOP):
        lines = world[f"logs:{service}"]
        message = rng.choice(lines)["msg"]
        first = min(line["ts"] for line in lines if message in line["msg"])[11:16]
        said = {"service": service, "pattern": message, "from_time": first}
        yield from true("log_pattern", [f"logs:{service}"], said)
        yield from false("log_pattern", [f"logs:{service}"], {**said, "from_time": "02:29"})
        yield from false("log_pattern", [f"logs:{service}"], {**said, "pattern": "segmentation fault"})

        bad = any(sample["status"] != 200 for sample in world[f"health:{service}"])
        states = ("degraded", "healthy_throughout") if bad else ("healthy_throughout", "degraded")
        yield from true("health", [f"health:{service}"], {"service": service, "status_summary": states[0]})
        yield from false("health", [f"health:{service}"], {"service": service, "status_summary": states[1]})

    for cause, sources in CAUSES.items():
        if cause != true_cause:
            yield from false("root_cause", sources, {"cause": cause})
            continue
        yield from true("root_cause", sources, {"cause": cause})
        if len(sources) > 1:
            yield "loosely cited", "root_cause", rng.sample(sources, len(sources) - 1), {"cause": cause}


def _prints_the_observed_number(claim_kind: str, facts: dict, text: str, world: dict) -> bool:
    """Whether the report's sentence carries the measured number, whatever was claimed."""
    if claim_kind == "metric_change":
        printed, observed = re.search(r"incident peak (\S+?)\.$", text), _observed(world, facts["metric"])[1]
    elif claim_kind == "within_limit":
        printed = re.search(r"at most (\S+) in", text)
        observed = max(point["value"] for point in _points(world, facts["metric"]))
    else:
        return True
    return bool(printed) and abs(float(printed.group(1)) - observed) <= 0.001 * max(observed, 1)


def run(worlds: int = 200, seed: int = 2026) -> dict:
    rng = random.Random(seed)
    counts = {group: Counter() for group in GROUPS}
    by_kind, by_cause, problems = {}, {cause: Counter() for cause in CAUSES}, []
    for n in range(worlds):
        incident, kind = RECORDED[n] if n < len(RECORDED) else VARIED[(n - len(RECORDED)) % len(VARIED)]
        world, true_cause = make_world(incident, kind, rng)
        for i, (group, claim_kind, cited, facts) in enumerate(labelled_claims(world, true_cause, rng)):
            shipped, _ = verify_all([Claim(f"w{n}-{i}", "A claim.", claim_kind, cited, facts)], world)
            counts[group]["shipped" if shipped else "rejected"] += 1
            if group in ("false", "true"):
                rows = [by_kind.setdefault(claim_kind, Counter())]
                if claim_kind == "root_cause":
                    rows.append(by_cause[facts["cause"]])
                for row in rows:
                    row[group] += 1
                    row[f"{group} wrong"] += bool(shipped) == (group == "false")
            wrong = (group in ("false", "bad citation") and shipped or group == "true" and not shipped
                     or shipped and not _prints_the_observed_number(claim_kind, facts, shipped[0].text, world))
            if wrong:
                problems.append({"world": f"{incident}, {kind}", "group": group, "kind": claim_kind,
                                 "citations": cited, "facts": facts, "shipped": bool(shipped)})
    return {
        "worlds": worlds, "seed": seed,
        "groups": {group: {"claims": sum(c.values()), "shipped": c["shipped"], "rejected": c["rejected"]}
                   for group, c in counts.items()},
        "by_kind": {k: dict(v) for k, v in sorted(by_kind.items())},
        "by_cause": {k: dict(v) for k, v in by_cause.items()},
        "problems": len(problems), "examples": problems[:10],
        # Agreement on a cause proves nothing unless it was true in some worlds and false in others.
        "passed": (not problems and all(sum(c.values()) for c in counts.values())
                   and all(c["true"] and c["false"] for c in by_cause.values())),
    }


def markdown(data: dict) -> str:
    notes = {"false": "Must all be rejected",
             "bad citation": "True facts, but uncited, made up or the wrong source. Must all be rejected",
             "true": "Must all ship",
             "near miss": "May ship, printed with the observed number",
             "loosely cited": "True, but rejected by the exact-citation rule"}

    def row(name: str, counts: dict) -> str:
        cells = (counts.get(key, 0) for key in ("false", "false wrong", "true", "true wrong"))
        return f"| {name} | {' | '.join(f'{cell:,}' for cell in cells)} |"

    causes = {STORM: "Retry storm", TLS: "Certificate expiry", CRASH: "Database crash", SURGE: "Traffic surge"}
    columns = "False | False that shipped | True | True that were rejected |\n|---|---|---|---|---|"
    return "\n".join([
        "# Verifier against an independent answer key", "",
        f"**{'PASS' if data['passed'] else 'FAIL'}.** The four recorded synthetic incidents and "
        f"{data['worlds'] - len(RECORDED)} seeded variants of them, seed {data['seed']}. No model calls. Reproduce "
        "with `python -m eval.oracle`.", "",
        "The answer key is worked out from the raw records in `eval/oracle.py`. It does not use the "
        "verifier's own checks.", "",
        "| Claims | Tried | Shipped | Rejected | Expected |", "|---|---|---|---|---|",
        *(f"| {group} | {g['claims']:,} | {g['shipped']:,} | {g['rejected']:,} | {notes[group]} |"
          for group, g in data["groups"].items()), "",
        f"| Kind of claim | {columns}", *(row(kind, counts) for kind, counts in data["by_kind"].items()), "",
        "All four causes are claimed in every variant. Each is true in some and false in the rest, so a verifier "
        "that accepts or rejects a cause by its name fails here.", "",
        "About a third of the variants have readings missing. Where that changes nothing, the cause still has to "
        "ship. Where it leaves the cause open, claiming it counts as false.", "",
        f"| Root cause | {columns}", *(row(causes[cause], counts) for cause, counts in data["by_cause"].items()), "",
        "## Near misses for each cause", "",
        "In these variants one thing is off, or missing readings leave it open. No root cause is established.", "",
        *(f"- {incident}: {', '.join(broken)}" for incident, (_, _, broken) in INCIDENTS.items()), "",
        "## What this does not show", "",
        "- The variants change four made-up incidents. They are still synthetic and have the same shape, so this "
        "is not evidence about real telemetry.",
        "- The same author wrote the rules, the incidents and this answer key.",
        "- Where a cause is true, it is clearly true. Close to a limit, such as a surge of exactly 1.5 times normal, "
        "a true cause can be rejected.",
        "- Claims are generated, not written by a model.",
        "- False peaks are off by at least 30% and false starts by at least 50%. The verifier accepts "
        "smaller errors on purpose: a peak up to 13% low or 15% high, and a start up to 25% low or 33% "
        "high. The report then prints the observed number.",
        "- **Loosely cited** claims are true and still rejected, because a claim has to cite exactly the "
        "sources its kind needs. A live model that cites one extra source loses a true claim.", ""])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--worlds", type=int, default=200)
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
