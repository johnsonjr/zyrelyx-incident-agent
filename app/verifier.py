"""Deterministic claim verifier.

A claim ships only when its cited tool outputs are exactly the ones its kind
requires and its structured facts match them. No model is involved, so stub
and live drafts pass through the same gate.

Two entry points:
  verify_all  the gate. Splits claims into shipped and rejected.
  explain     the audit record. Shows the evidence lines a verdict rests on
              and, for a rejection, the smallest change that would flip it.
              Every "would flip" statement is replayed through the gate
              before it is reported.
"""
from __future__ import annotations

import copy
import json
import math
import re
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from .telemetry import DAY, TelemetryService

METRIC_SOURCES = {
    "retry_attempts_per_min": "metrics:clients",
    "checkout_share_pct": "metrics:clients",
    "pool_active": "metrics:pool",
    "pool_wait": "metrics:pool",
    "p99_ms": "metrics:http",
    "error_rate_5xx_pct": "metrics:http",
    "requests_per_min": "metrics:http",
}
ROOT_SOURCES = {
    "events:deploys", "logs:checkout-api", "metrics:clients", "metrics:pool",
}
ROOT_CAUSE = "retry_storm_pool_saturation"
TLS_CAUSE = "tls_expiry"
CAUSE_SOURCES = {
    ROOT_CAUSE: ROOT_SOURCES,
    TLS_CAUSE: {"logs:payments-api"},
    "db_crash": {"metrics:pool"},
    "traffic_surge": {"metrics:http"},
}
FACT_FIELDS = {
    "deploy": {"service", "version", "time"},
    "config": {"service", "setting", "value"},
    "metric_change": {"metric", "from", "to"},
    "log_pattern": {"service", "pattern", "from_time"},
    "health": {"service", "status_summary"},
    "root_cause": {"cause"},
}
RETRY_ONSET = 1000
POOL_CAPACITY = 40
INCIDENT_START = "02:08"
_BASELINE_TOLERANCE = 0.25
_PEAK_TOLERANCE = 0.13
_TS_FORMAT = "%Y-%m-%dT%H:%M:%SZ"

_TLS_EXPIRED = re.compile(r"TLS certificate for (\S+) expired")
_TLS_REMAINING = re.compile(r"expires in (\d+) days")
_TLS_FAILURE = "TLS handshake failed: certificate expired"


@dataclass
class Claim:
    id: str
    text: str
    kind: str
    citations: list[str] = field(default_factory=list)
    facts: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Verdict:
    """`text` is the canonical rendering when supported, otherwise None."""
    code: str
    text: str | None = None
    reason: str | None = None
    expected: str = ""
    observed: str = ""

    @property
    def supported(self) -> bool:
        return self.code == "supported"


def _reject(code: str, reason: str, expected: str, observed: str) -> Verdict:
    return Verdict(code, None, reason, expected, observed)


def valid_claim_container(text, kind, citations, facts) -> bool:
    return (isinstance(text, str) and bool(text.strip()) and len(text) <= 1000
            and isinstance(kind, str) and isinstance(facts, dict)
            and isinstance(citations, list) and len(citations) <= 8
            and all(isinstance(cid, str) and cid and len(cid) <= 80 for cid in citations))


def _valid_facts(kind: str, facts: dict) -> bool:
    if kind not in FACT_FIELDS or facts.keys() != FACT_FIELDS[kind]:
        return False
    if kind == "metric_change":
        return (isinstance(facts["metric"], str) and facts["metric"] in METRIC_SOURCES
                and all(type(facts[key]) in (int, float) and 0 <= facts[key] <= 1e12
                        and math.isfinite(facts[key]) for key in ("from", "to")))
    if not all(isinstance(value, str) and value.strip() and len(value) <= 160
               for value in facts.values()):
        return False
    if "service" in facts and facts["service"] not in {"checkout-api", "payments-api"}:
        return False
    if kind == "deploy":
        return bool(re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", facts["version"])
                    and re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]", facts["time"]))
    if kind == "config":
        return (facts["setting"] in {"max_retries", "backoff_ms"}
                and bool(re.fullmatch(r"[0-9]{1,8}", facts["value"])))
    if kind == "log_pattern":
        return bool(re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", facts["from_time"])
                    and facts["pattern"] == facts["pattern"].strip())
    if kind == "health":
        return facts["status_summary"] in {"healthy_throughout", "degraded"}
    return True


def _required_sources(kind: str, facts: dict) -> set[str]:
    if kind == "deploy":
        return {"events:deploys"}
    if kind == "metric_change":
        return {METRIC_SOURCES[facts["metric"]]}
    if kind == "health":
        return {f"health:{facts['service']}"}
    if kind in {"config", "log_pattern"}:
        return {f"logs:{facts['service']}"}
    return CAUSE_SOURCES.get(facts["cause"], set())


# ------------------------------------------------------------- evidence reads

def _deployed_version(event: dict, service: str) -> str | None:
    words = event["msg"].split()
    if (event["service"] == service and event["kind"] == "deploy"
            and len(words) >= 3 and words[:2] == ["deploy", service]):
        return words[2]
    return None


def _metric_values(points: list[dict]) -> tuple[float, float] | None:
    baseline = [p["value"] for p in points if p["ts"][11:16] < INCIDENT_START]
    later = [p["value"] for p in points if p["ts"][11:16] >= INCIDENT_START]
    if not baseline or not later:
        return None
    return sum(baseline) / len(baseline), max(later)


def _clock(ts: str) -> str:
    return ts[11:19]


def _join(items) -> str:
    return ", ".join(sorted(items)) or "none"


# ---------------------------------------------------------------- root causes

def _verify_retry_storm(cited: dict) -> Verdict:
    deploys = [event["ts"] for event in cited["events:deploys"]
               if _deployed_version(event, "checkout-api") == "v2.14.0"]
    settings = [line["ts"] for line in cited["logs:checkout-api"]
                if line["service"] == "checkout-api"
                and {"retry_policy", "backoff_ms=0"} <= set(line["msg"].split())]
    retries = cited["metrics:clients"]["series"].get("retry_attempts_per_min", [])
    pool = cited["metrics:pool"]["series"].get("pool_active", [])
    first_retry = min((p["ts"] for p in retries if p["value"] > RETRY_ONSET), default=None)
    first_full = min((p["ts"] for p in pool if p["value"] >= POOL_CAPACITY), default=None)
    retry_baseline = any(p["ts"][11:16] < INCIDENT_START and p["value"] <= RETRY_ONSET
                         for p in retries)
    pool_baseline = any(p["ts"][11:16] < INCIDENT_START and p["value"] < POOL_CAPACITY
                        for p in pool)
    if (retry_baseline and pool_baseline and first_retry and first_full
            and any(deploy <= setting <= first_retry < first_full
                    for deploy in deploys for setting in settings)):
        return Verdict(
            "supported",
            text=("Likely cause: checkout-api v2.14.0 deployed with backoff_ms=0, "
                  "followed by elevated retries and payments-api pool saturation."),
            expected="Deploy, then backoff_ms=0, then retry spike, then full pool",
            observed=(f"Deploy {_clock(min(deploys))}, backoff_ms=0 {_clock(min(settings))}, "
                      f"retries over {RETRY_ONSET}/min {_clock(first_retry)}, "
                      f"pool {POOL_CAPACITY}/{POOL_CAPACITY} {_clock(first_full)}"))
    links = {
        "checkout-api v2.14.0 deploy": min(deploys, default=None),
        "backoff_ms=0 in checkout-api logs": min(settings, default=None),
        f"retries over {RETRY_ONSET}/min": first_retry,
        f"pool at {POOL_CAPACITY}/{POOL_CAPACITY}": first_full,
    }
    missing = [name for name, ts in links.items() if ts is None]
    if missing:
        observed = "Missing from the cited outputs: " + "; ".join(missing)
    elif not (retry_baseline and pool_baseline):
        observed = "No pre-incident samples to show that retries and the pool were normal"
    else:
        observed = "All links exist but out of order: " + "; ".join(
            f"{name} {_clock(ts)}" for name, ts in links.items())
    return _reject(
        "incomplete_causal_chain",
        "retry-storm evidence chain is incomplete in the cited telemetry",
        "Deploy, then backoff_ms=0, then retry spike, then full pool, in that order",
        observed)


def _verify_tls_expiry(cited: dict) -> Verdict:
    """Needs a recorded expiry followed by a handshake failure as the first
    error. A warning about a future expiry is never enough."""
    logs = sorted(cited["logs:payments-api"], key=lambda line: line["ts"])
    expired = next(((line["ts"], m.group(1)) for line in logs
                    if (m := _TLS_EXPIRED.fullmatch(line["msg"]))), None)
    first_error = next((line for line in logs if line["level"] == "ERROR"), None)
    if (expired and first_error and first_error["msg"] == _TLS_FAILURE
            and expired[0] <= first_error["ts"]):
        return Verdict(
            "supported",
            text=(f"Likely cause: the TLS certificate for {expired[1]} expired at "
                  f"{_clock(expired[0])} UTC, followed by TLS handshake failures in payments-api."),
            expected="A recorded expiry, then a handshake failure as the first error",
            observed=(f"Expiry {_clock(expired[0])}, "
                      f"first handshake failure {_clock(first_error['ts'])}"))
    reason = "no causal evidence of TLS expiry"
    remaining = next((m.group(1) for line in logs
                      if (m := _TLS_REMAINING.search(line["msg"]))), None)
    if remaining:
        reason += f" (cited warning says expires in {remaining} days)"
        observed = (f"The certificate was still valid, with {remaining} days left. "
                    "The logs record no expiry and no handshake failure")
    elif expired:
        observed = "An expiry is recorded, but the first error is not a handshake failure"
    else:
        observed = "The cited logs record no certificate expiry"
    return _reject("unsupported_root_cause", reason,
                   "A recorded expiry, then a handshake failure as the first error", observed)


def _verify_root_cause(cause: str, cited: dict) -> Verdict:
    if cause == ROOT_CAUSE:
        return _verify_retry_storm(cited)
    if cause == TLS_CAUSE:
        return _verify_tls_expiry(cited)

    # The remaining causes always fail closed. No single metrics output can
    # establish them, so the record only states what the evidence shows.
    expected, observed = "Direct evidence of this cause", "None in the cited outputs"
    if cause == "db_crash":
        points = cited["metrics:pool"]["series"].get("db_cpu_pct", [])
        expected = "Database metrics that stop or fall to zero, plus a recorded restart"
        if points:
            values = [p["value"] for p in points]
            observed = (f"Database CPU kept reporting ({len(values)} samples, {min(values)}% to "
                        f"{max(values)}%). No restart is recorded")
    elif cause == "traffic_surge":
        expected = "Request volume that climbs before latency does"
        values = _metric_values(cited["metrics:http"]["series"].get("requests_per_min", []))
        if values:
            change = (values[1] - values[0]) / values[0] * 100
            observed = (f"Request volume averaged {values[0]:.0f}/min and peaked at "
                        f"{values[1]:.0f}/min, a {change:+.1f}% change")
    return _reject("unsupported_root_cause",
                   "cited telemetry does not establish this root cause", expected, observed)


# ------------------------------------------------------------------- the gate

def _verify_facts(claim: Claim, evidence) -> Verdict:
    kind, facts = claim.kind, claim.facts
    service = facts.get("service")
    expected = observed = ""
    if kind == "deploy":
        version, when = facts["version"], facts["time"]
        seen = [(v, _clock(e["ts"])) for e in evidence if (v := _deployed_version(e, service))]
        expected = f"A {service} {version} deploy at {when}"
        observed = ("Recorded: " + "; ".join(f"{v} at {t}" for v, t in seen) if seen
                    else f"No {service} deploy is recorded")
        if (version, when) in seen:
            return Verdict("supported", f"{service} {version} deployed at {when} UTC.",
                           None, expected, observed)
    elif kind == "config":
        setting = f"{facts['setting']}={facts['value']}"
        seen = [word for e in evidence if e["service"] == service
                for word in e["msg"].split() if word.startswith(facts["setting"] + "=")]
        expected = f"{setting} in the {service} logs"
        observed = "Logged: " + ", ".join(seen) if seen else f"{facts['setting']} is never logged"
        if setting in seen:
            return Verdict("supported", f"{service} logs recorded {setting}.",
                           None, expected, observed)
    elif kind == "metric_change":
        metric = facts["metric"]
        values = _metric_values(evidence["series"].get(metric, []))
        if values is None:
            return _reject("missing_samples",
                           "metric requires both baseline and incident samples",
                           f"{metric} samples from before and after {INCIDENT_START}",
                           "The cited window covers only one side")
        baseline, peak = values
        expected = f"{metric} from {facts['from']:g} to {facts['to']:g}"
        observed = f"{metric} averaged {baseline:.4g}, then peaked at {peak:.4g}"
        if (math.isclose(baseline, facts["from"], rel_tol=_BASELINE_TOLERANCE)
                and math.isclose(peak, facts["to"], rel_tol=_PEAK_TOLERANCE)
                and (peak > baseline) == (facts["to"] > facts["from"])
                and (peak < baseline) == (facts["to"] < facts["from"])):
            return Verdict("supported",
                           f"{evidence['service']} {metric}: baseline average {baseline:.4g}, "
                           f"incident peak {peak:.4g}.", None, expected, observed)
    elif kind == "log_pattern":
        pattern = facts["pattern"]
        matches = sorted((e for e in evidence if e["service"] == service
                          and pattern in e["msg"]), key=lambda e: e["ts"])
        expected = f"{pattern!r} first logged at {facts['from_time']}"
        observed = (f"First match at {_clock(matches[0]['ts'])}" if matches
                    else "No log line matches")
        if matches and matches[0]["ts"][11:16] == facts["from_time"]:
            first = matches[0]
            return Verdict("supported",
                           f"{service} logged {first['msg']!r} at {_clock(first['ts'])} UTC.",
                           None, expected, observed)
    elif kind == "health":
        samples = [e for e in evidence if e["service"] == service]
        unhealthy = [e for e in samples if e["status"] != 200]
        expected = ("HTTP 200 in every sample" if facts["status_summary"] == "healthy_throughout"
                    else "At least one non-200 sample")
        observed = (f"{len(unhealthy)} of {len(samples)} samples were not HTTP 200" if samples
                    else "No health samples in the cited window")
        if samples and not unhealthy and facts["status_summary"] == "healthy_throughout":
            return Verdict("supported",
                           f"{service} returned HTTP 200 in all {len(samples)} cited samples.",
                           None, expected, observed)
        if unhealthy and facts["status_summary"] == "degraded":
            return Verdict("supported",
                           f"{service} returned non-200 status in {len(unhealthy)} of "
                           f"{len(samples)} cited health samples.", None, expected, observed)
    return _reject("contradicted_facts", "cited telemetry does not support the stated facts",
                   expected, observed)


def judge(claim: Claim, tool_outputs: dict) -> Verdict:
    """Apply every rule in order and return the first failure, or support."""
    kind, facts = claim.kind, claim.facts
    if not valid_claim_container(claim.text, kind, claim.citations, facts):
        return _reject("malformed_claim", "invalid claim field types",
                       "Text, kind, citations and facts with the right types",
                       "At least one field has the wrong type or size")
    if not claim.citations:
        return _reject("uncited", "claim cites no tool output",
                       "At least one tool-output id", "No citation")
    if len(set(claim.citations)) != len(claim.citations):
        return _reject("duplicate_citation", "duplicate citation",
                       "Each source cited once", "The same source is cited twice")
    for cid in claim.citations:
        if cid not in tool_outputs:
            if cid in TelemetryService.OUTPUT_IDS:
                return _reject("uncollected_citation",
                               f"citation {cid!r} was not collected in this run",
                               "A tool output collected in this run",
                               f"{cid} is a real source, but this run never fetched it")
            return _reject("fabricated_citation", f"fabricated citation {cid!r}",
                           "A tool output collected in this run", f"No tool returns {cid}")
    if not _valid_facts(kind, facts):
        fields = FACT_FIELDS.get(kind)
        return _reject("invalid_facts", "invalid or incomplete facts for claim kind",
                       (f"Valid values for: {_join(fields)}" if fields
                        else f"A known claim kind: {_join(FACT_FIELDS)}"),
                       (f"Facts given: {_join(map(str, facts))[:160]}" if fields
                        else f"Unknown kind {kind[:80]!r}"))
    if kind == "root_cause" and facts["cause"] not in CAUSE_SOURCES:
        return _reject("unsupported_root_cause",
                       "cited telemetry does not establish this root cause",
                       f"A cause the verifier can test: {_join(CAUSE_SOURCES)}",
                       f"Unknown cause {facts['cause']!r}")
    required = _required_sources(kind, facts)
    if set(claim.citations) != required:
        return _reject("citation_mismatch",
                       "citations do not exactly match the evidence required for this claim",
                       f"Exactly these sources: {_join(required)}",
                       f"Cited: {_join(claim.citations)}")
    cited = {cid: tool_outputs[cid] for cid in claim.citations}
    if kind == "root_cause":
        return _verify_root_cause(facts["cause"], cited)
    return _verify_facts(claim, next(iter(cited.values())))


def verify_claim(claim: Claim, tool_outputs: dict) -> str | None:
    """Return the rejection reason, or None when the claim is supported."""
    return judge(claim, tool_outputs).reason


def verify_all(claims: list[Claim], tool_outputs: dict) -> tuple[list[Claim], list[dict]]:
    shipped, rejected = [], []
    for claim in claims:
        verdict = judge(claim, tool_outputs)
        if verdict.supported:
            shipped.append(replace(claim, text=verdict.text))
        else:
            rejected.append({"claim_id": claim.id, "text": claim.text, "kind": claim.kind,
                             "citations": claim.citations, "code": verdict.code,
                             "reason": verdict.reason})
    return shipped, rejected


# --------------------------------------------------------------- explanations

def _log_line(entry: dict) -> str:
    return f"{_clock(entry['ts'])} {entry['level']} {entry['msg']}"


def _excerpt(cid: str, claim: Claim, payload) -> list[str]:
    """The lines of a cited output that bear on this claim, at most five."""
    facts = claim.facts
    if cid.startswith("logs:"):
        needles = {
            "config": [str(facts.get("setting"))],
            "log_pattern": [str(facts.get("pattern"))],
            "root_cause": {TLS_CAUSE: ["TLS"], ROOT_CAUSE: ["retry_policy"]}.get(
                str(facts.get("cause")), []),
        }.get(claim.kind, [])
        hits = [e for e in payload if any(n in e["msg"] for n in needles)]
        lines = [_log_line(e) for e in hits[:3]]
        if len(hits) > 3:
            lines.append(f"{len(hits) - 3} more matching lines")
        return lines or [f"{len(payload)} log lines, none relevant to this claim"]
    if cid.startswith("metrics:"):
        wanted = [facts.get("metric")] if claim.kind == "metric_change" else {
            "db_crash": ["db_cpu_pct", "pool_active"], "traffic_surge": ["requests_per_min"],
            ROOT_CAUSE: ["retry_attempts_per_min", "pool_active"],
        }.get(str(facts.get("cause")), [])
        lines = []
        for name, points in payload["series"].items():
            if name not in wanted or not points:
                continue
            values = _metric_values(points)
            incident = [p for p in points if p["ts"][11:16] >= INCIDENT_START]
            peak = max(incident or points, key=lambda p: p["value"])
            lines.append(f"{name}: " + (f"baseline {values[0]:.4g}, " if values else "")
                         + f"peak {peak['value']:.4g} at {_clock(peak['ts'])}")
        return lines or [f"Series here: {_join(payload['series'])}"]
    if cid.startswith("health:"):
        bad = [e for e in payload if e["status"] != 200]
        lines = [f"{len(payload)} samples, {len(payload) - len(bad)} returned HTTP 200"]
        return lines + [f"{_clock(e['ts'])} HTTP {e['status']} {json.dumps(e['detail'])}"
                        for e in bad[:2]]
    return [f"{_clock(e['ts'])} {e['msg']}" for e in payload[:5]] or ["No events in the window"]


def _corrected_facts(claim: Claim, outputs: dict) -> dict | None:
    """Replace the claim's facts with what its required source records."""
    facts = dict(claim.facts)
    if claim.kind == "root_cause":
        cause = next((c for c, sources in CAUSE_SOURCES.items() if sources <= outputs.keys()
                      and _verify_root_cause(c, {s: outputs[s] for s in sources}).supported), None)
        return {"cause": cause} if cause else None
    evidence = outputs[next(iter(_required_sources(claim.kind, facts)))]
    service = facts.get("service")
    if claim.kind == "deploy":
        event = next((e for e in reversed(evidence) if _deployed_version(e, service)), None)
        if event is None:
            return None
        facts.update(version=_deployed_version(event, service), time=_clock(event["ts"]))
    elif claim.kind == "config":
        prefix = facts["setting"] + "="
        value = next((w[len(prefix):] for e in evidence if e["service"] == service
                      for w in e["msg"].split() if w.startswith(prefix)), None)
        if value is None:
            return None
        facts["value"] = value
    elif claim.kind == "metric_change":
        values = _metric_values(evidence["series"].get(facts["metric"], []))
        if values is None:
            return None
        # Keep a stated number that is already within tolerance.
        for key, actual, tolerance in (("from", values[0], _BASELINE_TOLERANCE),
                                       ("to", values[1], _PEAK_TOLERANCE)):
            if not math.isclose(actual, facts[key], rel_tol=tolerance):
                rounded = float(f"{actual:.4g}")
                facts[key] = int(rounded) if rounded.is_integer() else rounded
    elif claim.kind == "log_pattern":
        first = min((e["ts"] for e in evidence if e["service"] == service
                     and facts["pattern"] in e["msg"]), default=None)
        if first is None:
            return None
        facts["from_time"] = first[11:16]
    elif claim.kind == "health":
        facts["status_summary"] = ("degraded" if facts["status_summary"] == "healthy_throughout"
                                   else "healthy_throughout")
    return facts


def _nearest_supported(claim: Claim, outputs: dict) -> Claim | None:
    """Smallest edit that passes the gate: citations alone, then facts."""
    if not valid_claim_container(claim.text, claim.kind, claim.citations, claim.facts) \
            or not _valid_facts(claim.kind, claim.facts):
        return None
    required = _required_sources(claim.kind, claim.facts)
    if required and required <= outputs.keys():
        recited = replace(claim, citations=sorted(required))
        if judge(recited, outputs).supported:
            return recited
    if claim.kind != "root_cause" and not required <= outputs.keys():
        return None
    facts = _corrected_facts(claim, outputs)
    if facts is None:
        return None
    candidate = replace(claim, facts=facts, citations=sorted(_required_sources(claim.kind, facts)))
    return candidate if judge(candidate, outputs).supported else None


def _tls_twin(outputs: dict) -> dict:
    """The same logs with a certificate that did expire before the errors."""
    logs = copy.deepcopy(outputs["logs:payments-api"])
    first_error = min((e["ts"] for e in logs if e["level"] == "ERROR"), default=f"{DAY}T02:12:00Z")
    onset = datetime.strptime(first_error, _TS_FORMAT)

    def line(seconds_before, level, msg):
        ts = (onset - timedelta(seconds=seconds_before)).strftime(_TS_FORMAT)
        return {"ts": ts, "service": "payments-api", "level": level, "msg": msg}

    return {**outputs, "logs:payments-api": logs + [
        line(30, "WARN", "TLS certificate for payments-db expired"),
        line(15, "ERROR", _TLS_FAILURE)]}


def _counterfactual(claim: Claim, outputs: dict) -> dict:
    """What would have to differ for this rejected claim to ship."""
    result: dict = {"changes": [], "supported_text": None, "evidence_twin": None}
    nearest = _nearest_supported(claim, outputs)
    if nearest:
        result["supported_text"] = judge(nearest, outputs).text
        if sorted(claim.citations) != nearest.citations:
            result["changes"].append({"field": "citations", "from": claim.citations,
                                      "to": nearest.citations})
        result["changes"] += [{"field": key, "from": claim.facts[key], "to": value}
                              for key, value in nearest.facts.items()
                              if claim.facts[key] != value]
    if (claim.kind == "root_cause" and claim.facts.get("cause") == TLS_CAUSE
            and claim.citations == ["logs:payments-api"] and claim.citations[0] in outputs):
        twin = _tls_twin(outputs)
        if judge(claim, twin).supported:
            result["evidence_twin"] = (
                "This exact claim ships if the logs also record the certificate "
                "expiring and a failed TLS handshake before the first error.")
    return result


def _plain_facts(facts) -> dict:
    """Facts are model output. Keep the record flat and JSON-safe."""
    if not isinstance(facts, dict):
        return {}
    return {str(k)[:80]: v if isinstance(v, (str, int, bool)) or v is None
            or (isinstance(v, float) and math.isfinite(v)) else repr(v)[:160]
            for k, v in list(facts.items())[:10]}


def explain(claim: Claim, tool_outputs: dict) -> dict:
    """Audit record for one drafted claim: verdict, evidence, counterfactual."""
    verdict = judge(claim, tool_outputs)
    record = {
        "claim_id": claim.id, "verdict": "shipped" if verdict.supported else "rejected",
        "kind": claim.kind, "draft_text": claim.text, "published_text": verdict.text,
        "facts": _plain_facts(claim.facts), "citations": claim.citations,
        "code": verdict.code, "reason": verdict.reason,
        "expected": verdict.expected, "observed": verdict.observed,
        "evidence": [], "counterfactual": None,
    }
    if verdict.code == "malformed_claim":
        return {**record, "citations": []}
    record["evidence"] = [
        {"citation": cid, "found": cid in tool_outputs,
         "lines": _excerpt(cid, claim, tool_outputs[cid]) if cid in tool_outputs else []}
        for cid in dict.fromkeys(claim.citations)]
    if not verdict.supported:
        record["counterfactual"] = _counterfactual(claim, tool_outputs)
    return record
