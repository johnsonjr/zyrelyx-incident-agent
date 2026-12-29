"""A free, deterministic drafter that stands in for the model.

It gets the same prompts a model gets and works only from what they contain. Its
rules are cruder than the verifier's on purpose: it goes by first impressions, so
partial evidence or a misleading alert can make it blame the wrong cause. It
plants nothing. False claims come from demo.py, and only when someone asks.
"""
from __future__ import annotations

import json
import re

from .causes import RETRY_STORM, RULES, SPLIT
from .routing import AREAS, LIMITS, alert_text, suspected_area

_SEVERITIES = {"critical": "SEV1", "sev1": "SEV1", "warning": "SEV2", "sev2": "SEV2"}
_LIMIT = {metric: (oid, limit) for oid, limits in LIMITS.items() for metric, limit in limits.items()}
_CAUSE_TEXT = {
    "tls_expiry": "The outage was caused by an expired TLS certificate.",
    "db_crash": "The outage was caused by the payments database going down.",
    "traffic_surge": "A surge in customer traffic caused the outage.",
    RETRY_STORM: "A retry storm from checkout-api filled the payments database connection pool.",
}


def triage(alert: dict) -> dict:
    """Triage from the alert's own words, the way a model is asked to."""
    area, _ = suspected_area(alert_text(alert))
    return {
        "severity": _SEVERITIES.get(str(alert.get("severity", "critical")).lower(), "SEV3"),
        "service": str(alert.get("service", "payments-api")),
        "summary": f"The alert points to {AREAS[area]}.",
        "suspected_area": area,
    }


def _claim(kind: str, cid: str, text: str, **facts) -> dict:
    return {"text": text, "kind": kind, "citations": [cid], "facts": facts}


def _rises(evidence: dict) -> list[tuple[str, str, float, float]]:
    """Metrics that at least double: (output, metric, first reading, highest from the split on)."""
    found = []
    for oid, output in evidence.items():
        for metric, readings in output["series"].items() if oid.startswith("metrics:") else ():
            before = [value for minute, value in readings.items() if minute < SPLIT]
            after = [value for minute, value in readings.items() if minute >= SPLIT]
            if before and after and max(after) > 0 and max(after) >= 2 * before[0] and metric != "db_cpu_pct":
                found.append((oid, metric, before[0], max(after)))
    return found


def _suspect(area: str, evidence: dict, first_error: str, rises: dict[str, float]) -> str | None:
    """The cause that looks likeliest at a glance, or none if nothing looks wrong."""
    logged = json.dumps(evidence.get("logs:payments-api", {}))
    if "certificate" in first_error or (area == "certificate" and "certificate" in logged):
        return "tls_expiry"
    if "refused" in first_error:
        return "db_crash"
    if rises.get("retry_attempts_per_min", 0) > 10 * _LIMIT["retry_attempts_per_min"][1]:
        return RETRY_STORM
    return "traffic_surge" if "requests_per_min" in rises else None


def draft(prompt: str) -> dict:
    """Claims about the evidence in a drafting prompt, and nothing else."""
    sections = dict(re.findall(r"^(ALERT|TRIAGE|EVIDENCE)\b[^\n]*:\n(.*)$", prompt, re.MULTILINE))
    triaged, evidence = json.loads(sections["TRIAGE"]), json.loads(sections["EVIDENCE"])
    claims = []

    deploys = [e for e in evidence.get("events:deploys", []) if e["kind"] == "deploy"]
    if deploys:
        latest = max(deploys, key=lambda e: e["ts"])
        version, at = latest["msg"].split()[2], latest["ts"][11:19]
        claims.append(_claim("deploy", "events:deploys", f"{latest['service']} {version} was deployed at {at} UTC.",
                             service=latest["service"], version=version, time=at))

    logs = {oid: output["lines"] for oid, output in evidence.items() if oid.startswith("logs:")}
    for oid, lines in logs.items():
        for line in lines:
            if setting := re.search(r"\bretry_policy\b.*\bbackoff_ms=(\d+)\b", line["msg"]):
                claims.append(_claim("config", oid, f"{line['service']} runs with backoff_ms={setting[1]}.",
                                     service=line["service"], setting="backoff_ms", value=setting[1]))

    rises = _rises(evidence)
    for oid, metric, start, peak in rises:
        claims.append(_claim("metric_change", oid, f"{metric} rose from {start:g} to {peak:g}.",
                             **{"metric": metric, "from": start, "to": peak}))

    first_error = ""
    for oid, lines in logs.items():
        if error := next((line for line in lines if line["level"] == "ERROR"), None):
            first_error = first_error or error["msg"]
            claims.append(_claim("log_pattern", oid, f"{error['service']} logged '{error['msg']}' from "
                                 f"{error['ts'][11:16]} UTC.", service=error["service"], pattern=error["msg"],
                                 from_time=error["ts"][11:16]))

    failing = False
    for oid, samples in evidence.items():
        if oid.startswith("health:") and samples:
            service, bad = oid.removeprefix("health:"), any(s["status"] != 200 for s in samples)
            failing |= bad
            claims.append(_claim("health", oid, f"{service} {'failed some health checks' if bad else 'stayed healthy'}.",
                                 service=service, status_summary="degraded" if bad else "healthy_throughout"))

    cause = _suspect(triaged.get("suspected_area", ""), evidence, first_error, {m: peak for _, m, _, peak in rises})
    highest = {metric: max(evidence[oid]["series"][metric].values()) for metric, (oid, _) in _LIMIT.items()
               if evidence.get(oid, {}).get("series", {}).get(metric)}
    if not (failing or first_error or any(value > _LIMIT[metric][1] for metric, value in highest.items())):
        claims += [_claim("within_limit", _LIMIT[metric][0], f"{metric} stayed within its limit of "
                          f"{_LIMIT[metric][1]}, at {value:g} or less.", metric=metric)
                   for metric, value in highest.items()]
    elif cause and RULES[cause].sources <= evidence.keys():
        claims.append({"text": _CAUSE_TEXT[cause], "kind": "root_cause", "citations": sorted(RULES[cause].sources),
                       "facts": {"cause": cause}})
    return {"claims": claims}
