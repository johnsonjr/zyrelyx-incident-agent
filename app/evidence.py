"""Claimed vs. observed: what a claim says beside what its cited tool outputs
show, and which exact records decided the verdict.

This explains verdicts, it does not make them. Calculations and tolerances
come from the verifier in agents.py so the two cannot disagree.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import agents

# Rejected before any telemetry was compared, so there is no observed value.
UNCOMPARED = {"invalid_claim", "missing_citations", "malformed_citations", "duplicate_citation",
              "unknown_evidence", "invalid_facts", "citation_mismatch", "unusable_evidence"}

PLAIN_ENGLISH = {
    "invalid_claim": "The claim itself is not well formed, so there is nothing to check.",
    "missing_citations": "The claim points to no evidence. Without a citation it cannot ship.",
    "malformed_citations": "The citations are not a readable list of tool-output ids.",
    "duplicate_citation": "The same output is cited twice, which would make the support look stronger than it is.",
    "unknown_evidence": "The claim cites a tool output that does not exist in this run. Nothing backs it.",
    "invalid_facts": "The claim's facts are incomplete or not in a form that can be checked against telemetry.",
    "citation_mismatch": "The cited outputs are real, but they are not the ones that could prove this claim.",
    "unusable_evidence": "The cited output came back malformed, so it cannot support anything.",
    "insufficient_evidence": "The cited output does not cover enough time to compare before and after.",
    "unsupported_facts": "The cited output is real, but what it shows does not match the claim.",
    "unsupported_root_cause": "The cited output is real, but it does not show that this caused the incident.",
}
CAUSES = {
    "tls_expiry": "TLS certificate expiry", "db_crash": "Database crash",
    "traffic_surge": "Customer traffic surge",
    "retry_storm_pool_saturation": "Retry storm saturating the DB pool",
}


@dataclass(frozen=True)
class Row:
    label: str
    claimed: object
    observed: str
    match: bool | None  # None: never compared


@dataclass(frozen=True)
class Record:
    """One record inside a captured output: a list item, or a point in a series."""
    citation: str
    series: str | None
    index: int
    text: str


@dataclass
class Finding:
    rows: list[Row] = field(default_factory=list)
    records: list[Record] = field(default_factory=list)
    chart: Record | None = None  # the point to mark on its series


def number(value) -> str:
    return format(value, ",.4g") if abs(value) < 10_000 else format(value, ",.0f")


def _clock(ts: str) -> str:
    return ts[11:19]


def _point(cid: str, metric: str, index: int, point: dict) -> Record:
    return Record(cid, metric, index, f"{_clock(point['ts'])}  {metric} = {number(point['value'])}")


def _line(cid: str, index: int, line: dict) -> Record:
    if "status" in line:
        text = f"HTTP {line['status']}  {', '.join(f'{k}: {v}' for k, v in line['detail'].items())}"
    else:
        text = f"{line['level']}  {line['msg']}" if "level" in line else line["msg"]
    return Record(cid, None, index, f"{_clock(line['ts'])}  {text}")


def _peak(cid: str, metric: str, points: list[dict]) -> Record | None:
    later = [(i, p) for i, p in enumerate(points) if p["ts"][11:16] >= "02:08"]
    return _point(cid, metric, *max(later, key=lambda item: item[1]["value"])) if later else None


def _uncompared(claim: dict, outputs: dict) -> Finding:
    code, citations = claim["reason_code"], claim["citations"]
    if code == "missing_citations":
        rows = [Row("Citation", "none", "a captured tool output is required", False)]
    elif code == "malformed_citations":
        rows = [Row("Citations", ", ".join(citations) or "unreadable", claim["reason"], False)]
    elif code == "duplicate_citation":
        rows = [Row("Citations", ", ".join(citations), "each output may be cited once", False)]
    elif code == "citation_mismatch":
        needed = agents._required_sources(claim["kind"], claim["facts"])
        rows = [Row("Citations", ", ".join(citations),
                    f"needs exactly: {', '.join(sorted(needed))}" if needed
                    else "no output can establish this cause", False)]
    elif code == "unknown_evidence":
        rows = [Row("Citation", cid, "captured in this run" if cid in outputs
                    else "no such tool output exists in this run", cid in outputs)
                for cid in citations]
    else:
        rows = [Row("Claim", claim["kind"] or "unreadable", claim["reason"], False)]
    rows += [Row(name, value, "—", None) for name, value in claim["facts"].items()]
    return Finding(rows)


def _metric(facts: dict, cid: str, output: dict) -> Finding:
    metric, points = facts["metric"], output["series"].get(facts["metric"], [])
    values = agents._metric_values(points)
    peak = _peak(cid, metric, points)
    if values is None:
        early = sum(p["ts"][11:16] < "02:08" for p in points)
        return Finding([
            Row("Start (average before 02:08)", number(facts["from"]), f"{early} samples", early > 0),
            Row("Peak (from 02:08)", number(facts["to"]), f"{len(points) - early} samples",
                len(points) > early)], [peak] if peak else [])
    baseline, top = values
    start_ok, peak_ok, direction_ok = agents.metric_agreement(facts, baseline, top)
    rows = [Row("Start (average before 02:08)", number(facts["from"]), number(baseline), start_ok),
            Row("Peak (from 02:08)", number(facts["to"]), f"{number(top)} at {peak.text[:5]}", peak_ok)]
    if not direction_ok:
        rows.append(Row("Direction", "rises" if facts["to"] > facts["from"] else "does not rise",
                        "rises" if top > baseline else "does not rise", False))
    records = [peak]
    if not start_ok:
        records = [_point(cid, metric, i, p) for i, p in enumerate(points)
                   if p["ts"][11:16] < "02:08"] + records
    return Finding(rows, records, peak)


def _deploy(facts: dict, cid: str, events: list[dict]) -> Finding:
    found = [(i, e) for i, e in enumerate(events)
             if e["service"] == facts["service"] and e["kind"] == "deploy"]
    if not found:
        return Finding([Row("Deploy", f"{facts['service']} {facts['version']}",
                            f"no {facts['service']} deploy on record", False)],
                       [_line(cid, i, e) for i, e in enumerate(events)])
    index, event = next((item for item in found
                         if agents._deploy_matches(item[1], facts["service"], facts["version"])),
                        found[-1])
    same_version = agents._deploy_matches(event, facts["service"], facts["version"])
    return Finding([
        Row("Version", facts["version"], event["msg"].split()[2], same_version),
        Row("Deployed at", facts["time"], _clock(event["ts"]), _clock(event["ts"]) == facts["time"]),
    ], [_line(cid, index, event)])


def _config(facts: dict, cid: str, lines: list[dict]) -> Finding:
    prefix = f"{facts['setting']}="
    found = [(i, line, token.removeprefix(prefix)) for i, line in enumerate(lines)
             if line["service"] == facts["service"]
             for token in line["msg"].split() if token.startswith(prefix)]
    values = [value for _, _, value in found]
    return Finding([Row(facts["setting"], facts["value"],
                        ", ".join(dict.fromkeys(values)) or f"never logged in {len(lines)} lines",
                        facts["value"] in values)],
                   [_line(cid, i, line) for i, line, _ in found])


def _log_pattern(facts: dict, cid: str, lines: list[dict]) -> Finding:
    found = sorted(((i, line) for i, line in enumerate(lines)
                    if line["service"] == facts["service"] and facts["pattern"] in line["msg"]),
                   key=lambda item: item[1]["ts"])
    if not found:
        return Finding([Row("Log text", facts["pattern"], f"not found in {len(lines)} lines", False)])
    index, first = found[0]
    return Finding([
        Row("Log text", facts["pattern"], f"found in {len(found)} of {len(lines)} lines", True),
        Row("First seen", facts["from_time"], _clock(first["ts"]),
            first["ts"][11:16] == facts["from_time"]),
    ], [_line(cid, index, first)])


def _health(facts: dict, cid: str, samples: list[dict]) -> Finding:
    failing = [(i, s) for i, s in enumerate(samples) if s["status"] != 200]
    observed = "degraded" if failing else "healthy_throughout"
    detail = (f"{len(failing)} of {len(samples)} checks failed" if failing
              else f"all {len(samples)} checks returned HTTP 200" if samples else "no checks")
    return Finding([Row("Health", facts["status_summary"].replace("_", " "), detail,
                        bool(samples) and facts["status_summary"] == observed)],
                   [_line(cid, i, s) for i, s in (failing or list(enumerate(samples))[:1])])


def _cause(facts: dict, cited: dict) -> Finding:
    cause = facts["cause"]
    claimed = CAUSES[cause]
    if cause == "tls_expiry":
        cid = "logs:payments-api"
        found = [(i, e) for i, e in enumerate(cited[cid]) if "certificate" in e["msg"].lower()]
        return Finding([Row("Root cause", claimed, "; ".join(e["msg"] for _, e in found)
                            or "no certificate message in the cited logs", False)],
                       [_line(cid, i, e) for i, e in found])
    if cause == "db_crash":
        cid = "metrics:pool"
        points = cited[cid]["series"].get("db_cpu_pct", [])
        values = [p["value"] for p in points]
        observed = (f"database CPU stayed between {number(min(values))}% and {number(max(values))}% "
                    f"across all {len(values)} samples" if values else "no database samples")
        extremes = ([values.index(min(values)), values.index(max(values))] if values else [])
        records = [_point(cid, "db_cpu_pct", i, points[i]) for i in extremes]
        return Finding([Row("Root cause", claimed, observed, False)], records,
                       records[-1] if records else None)
    if cause == "traffic_surge":
        cid = "metrics:http"
        points = cited[cid]["series"].get("requests_per_min", [])
        values, peak = agents._metric_values(points), _peak(cid, "requests_per_min", points)
        observed = (f"requests averaged {number(values[0])}/min and peaked at {number(values[1])}/min"
                    if values else "not enough samples to compare")
        return Finding([Row("Root cause", claimed, observed, False)], [peak] if peak else [], peak)
    return _retry_storm(cited)


def _retry_storm(cited: dict) -> Finding:
    deploys, settings, retry, full = agents.retry_storm_chain(cited)
    steps = [
        ("1. Deploy", "checkout-api v2.14.0 ships", deploys[0] if deploys else None,
         "events:deploys", None),
        ("2. Config", "backoff_ms=0 is logged", settings[0] if settings else None,
         "logs:checkout-api", None),
        ("3. Retries", "retries pass 1,000/min", retry, "metrics:clients", "retry_attempts_per_min"),
        ("4. Pool", "pool reaches 40 of 40", full, "metrics:pool", "pool_active"),
    ]
    finding, previous = Finding(), ""
    for label, claimed, ts, cid, series in steps:
        in_order = ts is not None and (ts > previous if label == "4. Pool" else ts >= previous)
        observed = "not in the cited output" if ts is None else f"at {_clock(ts)}"
        finding.rows.append(Row(label, claimed, observed if in_order or ts is None
                                else f"{observed}, out of order", in_order))
        if ts is None:
            continue
        previous = ts
        records = cited[cid]["series"][series] if series else cited[cid]
        index = next(i for i, r in enumerate(records) if r["ts"] == ts and (
            series or "backoff_ms=0" in r["msg"] or cid == "events:deploys"))
        finding.records.append(_point(cid, series, index, records[index]) if series
                               else _line(cid, index, records[index]))
    return finding


def explain(claim: dict, outputs: dict) -> Finding:
    """Compare a shipped or rejected claim from a report with that report's
    own captured outputs."""
    code = claim.get("reason_code")
    if code in UNCOMPARED:
        return _uncompared(claim, outputs)
    kind, facts = claim["kind"], claim["facts"]
    cited = {cid: outputs[cid] for cid in claim["citations"]}
    if kind == "root_cause":
        finding = _cause(facts, cited)
    else:
        cid, output = next(iter(cited.items()))
        finding = {"metric_change": _metric, "deploy": _deploy, "config": _config,
                   "log_pattern": _log_pattern, "health": _health}[kind](facts, cid, output)
    if code and all(row.match for row in finding.rows):
        finding.rows.append(Row("Verdict", "supported", claim["reason"], False))
    return finding
