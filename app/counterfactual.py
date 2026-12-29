"""What would have to be true for a rejected claim to ship.

Every rejection gets one note: a plain sentence plus the values behind it. The
verifier has the last word here too. A changed claim is offered only after the
verifier has accepted it against this run's own evidence.
"""
from __future__ import annotations

import itertools
import logging
import math
import re

from . import agents
from .causes import RULES, SPLIT, Change, apply_changes, number
from .incidents import DAY
from .telemetry import TelemetryService

_LOG = logging.getLogger(__name__)
_KINDS = ", ".join(agents.FACT_FIELDS)
_FORMATS = {
    "service": "checkout-api or payments-api",
    "version": "such as v2.14.0",
    "time": "HH:MM:SS",
    "from_time": "HH:MM",
    "setting": "max_retries or backoff_ms",
    "value": "a whole number of up to 8 digits, given as text",
    "metric": f"one of {', '.join(agents.METRIC_SOURCES)}",
    "from": "a number from 0 to 1e12",
    "to": "a number from 0 to 1e12",
    "pattern": "text of 1 to 160 characters with no spaces at either end",
    "status_summary": "healthy_throughout or degraded",
    "cause": f"one of {', '.join(RULES)}",
}
# Well-formed facts, to test one claimed value at a time against the verifier.
_VALID = {
    "deploy": {"service": "checkout-api", "version": "v2.14.0", "time": "02:07:41"},
    "config": {"service": "checkout-api", "setting": "backoff_ms", "value": "0"},
    "metric_change": {"metric": "pool_active", "from": 12, "to": 40},
    "within_limit": {"metric": "p99_ms"},
    "log_pattern": {"service": "checkout-api", "pattern": "deploy", "from_time": "02:07"},
    "health": {"service": "checkout-api", "status_summary": "degraded"},
    "root_cause": {"cause": agents.ROOT_CAUSE},
}


def counterfactual(claim: dict, outputs: dict, routing: dict, window=None) -> dict:
    """The note for one entry of a report's claims_rejected.

    `fix` says what kind of change is needed: change_claim, repair_claim (its
    form is wrong), collect_evidence, different_evidence (the telemetry would
    have to say something else) or not_provable (the claim names a cause the
    verifier has no rule for).
    """
    note = _Note(outputs, routing, window)
    try:
        return note.write(claim)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        # The verifier only reads as far as it needs to, so it can judge a claim
        # against evidence that is malformed further on.
        _LOG.exception("No counterfactual for claim %s: its evidence could not be read",
                       claim["claim_id"])
        return note.write({**claim, "reason_code": "unusable_evidence"})


class _Note:
    def __init__(self, outputs: dict, routing: dict, window):
        self.outputs, self.routing = outputs, routing
        self.window = window if isinstance(window, (list, tuple)) and len(window) == 2 else None
        self.skipped = {oid: skip["reason"] for skip in routing["skipped_tools"]
                        for oid in skip["outputs"]}

    def write(self, claim: dict) -> dict:
        code = claim["reason_code"]
        if code == "invalid_claim":
            return _note("repair_claim", "The claim would need three things: text of 1 to 1,000 "
                         f"characters, a kind that is one of {_KINDS}, and facts given as named values.")
        if code == "invalid_facts":
            return self._facts_format(claim)
        if code == "unusable_evidence":
            return _note("collect_evidence", f"{_ids(claim['citations'])} would have to come back "
                         "well formed. What this run captured could not be read, so it has to be "
                         "collected again.", rerun={"collect": claim["citations"]})
        if code in ("insufficient_evidence", "unsupported_facts", "unsupported_root_cause"):
            return getattr(self, f"_{claim['kind']}")(claim, claim["facts"])
        return self._citations(claim)

    def _corrected(self, claim: dict, citations=None, **facts) -> dict | None:
        """The claim with these changes, if the verifier would then ship it."""
        changed = {"kind": claim["kind"], "citations": citations or claim["citations"],
                   "facts": {**claim["facts"], **facts}}
        reason = agents.verify_claim(agents.Claim(id="", text="-", **changed), self.outputs)
        return changed if reason is None else None

    def _outside_window(self, facts: dict) -> str:
        """The claimed time, if this run never looked at it."""
        at = (facts.get("time") or facts.get("from_time") or "")[:5]
        return at if at and self.window and not self.window[0] <= at <= self.window[1] else ""

    def _widen(self, at: str) -> str:
        return (f" This run only looked at {self.window[0]} to {self.window[1]}, "
                f"so the window would have to include {at}.")

    # ------------------------------------------------------------ form

    def _facts_format(self, claim: dict) -> dict:
        kind, facts = claim["kind"], claim["facts"]
        if kind not in _VALID:
            return _note("repair_claim", f"The kind would have to be one of {_KINDS}.")
        fields = _VALID[kind]
        # Records shorten long text and describe odd types, such as "(list)".
        altered = {key for key, value in facts.items() if isinstance(value, str)
                   and (len(value) >= 160 or re.fullmatch(r"\([A-Za-z]\w*\)", value))}
        wrong = [key for key in fields if key not in facts or key in altered
                 or not agents._valid_facts(kind, {**fields, key: facts[key]})]
        extra = [key for key in facts if key not in fields]
        parts = []
        if wrong or not extra:
            needed = {key: _FORMATS[key] for key in wrong or fields}
            parts.append(f"A {kind} claim would need valid facts: " + "; ".join(
                f"{key} ({form})" for key, form in needed.items()) + ".")
        if extra:
            parts.append(f"It would have to leave out {', '.join(extra)}, "
                         f"because a {kind} claim has only {', '.join(fields)}.")
        return _note("repair_claim", " ".join(parts),
                     required_facts={key: _FORMATS[key] for key in fields})

    def _citations(self, claim: dict) -> dict:
        code, kind, facts, cited = (claim[key] for key in ("reason_code", "kind", "facts", "citations"))
        parts = {
            "missing_citations": ["The claim would have to cite the captured output that proves it."],
            "malformed_citations": ["The citations would have to be a list of 1 to 8 different "
                                    "output ids, each one plain text of up to 80 characters."],
            "duplicate_citation": ["Each output would have to be cited only once."],
        }.get(code, [])
        if code == "unknown_evidence":
            parts = [self._why_missing(cid) for cid in cited if cid not in self.outputs]
        if not agents._valid_facts(kind, facts):
            form = self._facts_format(claim)
            return {**form, "condition": " ".join([*parts, form["condition"]])}
        needed = sorted(agents._required_sources(kind, facts))
        if not needed:
            supported = self._supported_cause()
            return _note("not_provable", " ".join([*parts, "The verifier has no rule for this cause, so no evidence "
                         "could confirm it.", *self._also(supported)]), corrected_claim=supported)
        if code == "unknown_evidence" and set(cited) == set(needed):
            return self._uncaptured(claim, parts)

        parts.append(f"A claim like this has to cite exactly {_ids(needed)}.")
        fixed = {**claim, "citations": needed}
        if corrected := self._corrected(claim, needed):
            parts.append("With that one change it would ship.")
            return _note("change_claim", " ".join(parts), corrected_claim=corrected)
        problem = agents.verify_all([agents.Claim(id="", text="-", kind=kind, citations=needed,
                                                  facts=facts)], self.outputs, self.skipped)[1][0]
        rest = self.write({**fixed, "reason_code": problem["reason_code"], "reason": problem["reason"]})
        return {**rest, "required_citations": needed,
                "condition": " ".join([*parts, "That alone is not enough.", rest["condition"]])}

    def _why_missing(self, cid: str) -> str:
        if cid in self.skipped:
            return f"{cid} is a real source, but this run skipped it because {self.skipped[cid]}."
        if cid in TelemetryService.OUTPUT_IDS:
            return f"{cid} is a real source, but this run did not capture it: " + (
                "its tool failed." if self.routing["initial_tools"]
                else "no tool covers the service this incident names.")
        return f"No evidence source named “{cid}” exists, so no rerun could provide it."

    def _uncaptured(self, claim: dict, parts: list[str]) -> dict:
        """The right sources are cited, but at least one was not collected."""
        missing = [cid for cid in claim["citations"] if cid not in self.outputs]
        rerun = {"collect": missing}
        if any(cid in self.skipped for cid in missing):
            rerun["diagnostic_scope"] = "full"
            parts.append(f'Rerun with diagnostic_scope "full", or collect {_ids(missing)}, '
                         "so the verifier can check the claim.")
        elif self.routing["initial_tools"]:
            parts.append(f"The run would have to be repeated with {_ids(missing)} available.")
        else:
            parts.append("The alert would have to name checkout-api or payments-api.")
        supported = self._supported_cause() if claim["kind"] == "root_cause" else None
        note = " ".join([*parts, *self._also(supported)])
        if at := self._outside_window(claim["facts"]):
            note += self._widen(at)
            rerun["window_must_include"] = at
        return _note("collect_evidence", note, rerun=rerun, corrected_claim=supported)

    # ------------------------------------------------------------ facts

    def _metric_change(self, claim: dict, facts: dict) -> dict:
        metric = facts["metric"]
        points = self.outputs[claim["citations"][0]]["series"].get(metric, [])
        values = agents._metric_values(points)
        if values is None:
            before = sum(p["ts"][11:16] < SPLIT for p in points)
            note = (f"{metric} would need at least one sample before {SPLIT} and one from {SPLIT} on. "
                    f"The cited output has {before} before and {len(points) - before} after.")
            return _note("collect_evidence", note + (self._widen(f"both sides of {SPLIT}")
                                                     if self.window else ""),
                         rerun={"window_must_include": SPLIT})
        baseline, peak = values
        start_ok, peak_ok, _ = agents.metric_agreement(facts, baseline, peak)
        needs = []
        if not start_ok:
            needs.append(f"average {_span(_range(facts['from'], agents.START_TOLERANCE))} before "
                         f"{SPLIT} (it averaged {number(baseline)})")
        if not peak_ok:
            needs.append(f"peak {_span(_range(facts['to'], agents.PEAK_TOLERANCE))} from {SPLIT} on "
                         f"(it peaked at {number(peak)})")
        if not needs:
            way = ("rise" if facts["to"] > facts["from"] else
                   "fall" if facts["to"] < facts["from"] else "stay level")
            needs.append(f"{way} (it went from {number(baseline)} to {number(peak)})")
        note = f"As written, it would need {metric} to {' and '.join(needs)}."

        observed = {"from": _whole(round(baseline, 2)), "to": peak}
        corrected = (self._corrected(claim, **{key: observed[key] for key, ok in
                                               (("from", start_ok), ("to", peak_ok)) if not ok})
                     or self._corrected(claim, **observed))
        accepted = {"from": _range(baseline, agents.START_TOLERANCE),
                    "to": _range(peak, agents.PEAK_TOLERANCE)}
        if corrected:
            new = corrected["facts"]
            note += f" It would ship if it said from {number(new['from'])} to {number(new['to'])}"
            field, noun = ("to", "peak") if start_ok else ("from", "start")
            low, high = accepted[field]
            if start_ok != peak_ok and low < high and all(self._corrected(claim, **{field: v}) for v in (low, high)):
                note += f"; any {noun} {_span(accepted[field])} is close enough"
            note += "."
        return _note("change_claim" if corrected else "different_evidence", note,
                     corrected_claim=corrected,
                     metric={"name": metric, "claimed": {"from": facts["from"], "to": facts["to"]},
                             "observed": observed, "accepted": accepted})

    def _within_limit(self, claim: dict, facts: dict) -> dict:
        metric, cid = facts["metric"], claim["citations"][0]
        limit, points = agents.ALERT_LIMITS[metric], self.outputs[cid]["series"].get(facts["metric"], [])
        if not points:
            return _note("collect_evidence", f"{cid} would need at least one {metric} sample, and all of them at "
                         f"{limit} or less." + (f" This run captured none between {self.window[0]} and "
                                                f"{self.window[1]}." if self.window else ""))
        over = [p for p in points if p["value"] > limit]
        baseline = agents._metric_values(points)
        corrected = baseline and self._corrected({
            "kind": "metric_change", "citations": [cid],
            "facts": {"metric": metric, "from": _whole(round(baseline[0], 2)), "to": baseline[1]}})
        note = (f"Every {metric} reading would have to be {limit} or less. {len(over)} of {len(points)} "
                f"{'was' if len(over) == 1 else 'were'} higher, the first at {over[0]['ts'][11:16]} with "
                f"{number(over[0]['value'])}.")
        if corrected:
            note += (f" A claim that it went from {number(corrected['facts']['from'])} to "
                     f"{number(corrected['facts']['to'])} would ship.")
        return _note("change_claim" if corrected else "different_evidence", note, corrected_claim=corrected)

    def _deploy(self, claim: dict, facts: dict) -> dict:
        service, version, at = facts["service"], facts["version"], facts["time"]
        events = [e for e in self.outputs[claim["citations"][0]]
                  if e["service"] == service and e["kind"] == "deploy" and len(e["msg"].split()) > 2]
        entry = f"deploy {service} {version}"
        note = f"The deploy log would need the entry “{entry}” at {at}."
        # Nearest first: the same version, then the same time, then the latest.
        events.sort(key=lambda e: (e["msg"].split()[2] == version, e["ts"][11:19] == at, e["ts"]))
        corrected = None
        if events:
            nearest = events[-1]
            real = {"version": nearest["msg"].split()[2], "time": nearest["ts"][11:19]}
            note += f" It has {service} {real['version']} at {real['time']}"
            corrected = self._corrected(claim, **real)
            note += ", and a claim that said so would ship." if corrected else "."
        else:
            note += f" It has no {service} deploy."
        return self._absent(note, corrected, claim, facts, {
            "ts": f"{DAY}T{at}Z", "service": service, "kind": "deploy", "msg": entry})

    def _config(self, claim: dict, facts: dict) -> dict:
        service, setting = facts["service"], facts["setting"]
        prefix, lines = f"{setting}=", self.outputs[claim["citations"][0]]
        logged = [token.removeprefix(prefix) for line in lines if line["service"] == service
                  for token in line["msg"].split() if token.startswith(prefix)]
        wanted = f"{prefix}{facts['value']}"
        note = f"A {service} log line would have to contain “{wanted}”."
        corrected = self._corrected(claim, value=logged[-1]) if logged else None
        if logged:
            note += f" The log says {prefix}{logged[-1]}"
            note += ", and a claim with that value would ship." if corrected else "."
        else:
            note += f" No captured line sets {setting}."
        return self._absent(note, corrected, claim, facts,
                            {"service": service, "level": "INFO", "msg": wanted})

    def _log_pattern(self, claim: dict, facts: dict) -> dict:
        service, pattern, at = facts["service"], facts["pattern"], facts["from_time"]
        found = sorted(line["ts"] for line in self.outputs[claim["citations"][0]]
                       if line["service"] == service and pattern in line["msg"])
        note = f"The first {service} log line containing “{pattern}” would have to be at {at}."
        if not found:
            note += " No captured line contains it."
            return self._absent(note, None, claim, facts, {
                "ts": f"{DAY}T{at}:00Z", "service": service, "level": "INFO", "msg": pattern})
        first = found[0][11:16]
        corrected = self._corrected(claim, from_time=first)
        note += f" It first appears at {found[0][11:19]}"
        note += f", so a claim that said {first} would ship." if corrected else "."
        return self._absent(note, corrected, claim, facts, None if at > first else {
            "ts": f"{DAY}T{at}:00Z", "service": service, "level": "INFO", "msg": pattern})

    def _health(self, claim: dict, facts: dict) -> dict:
        service, claimed = facts["service"], facts["status_summary"]
        cid = claim["citations"][0]
        samples = [s for s in self.outputs[cid] if s["service"] == service]
        failed = [s for s in samples if s["status"] != 200]
        healthy = claimed == "healthy_throughout"
        if not samples:
            note = f"{cid} would need at least one health check, and " + (
                "all of them passing." if healthy else "one that failed.") + " This run captured none"
            note += (f" between {self.window[0]} and {self.window[1]}, so it would have to look at "
                     "another time." if self.window else ".")
            return _note("collect_evidence", note)
        if healthy:
            note = (f"All {len(samples)} {service} health checks would have to return HTTP 200. "
                    f"{len(failed)} did not, the first at {failed[0]['ts'][11:16]} "
                    f"with HTTP {failed[0]['status']}.")
        else:
            note = (f"At least one {service} health check would have to fail. "
                    f"All {len(samples)} returned HTTP 200.")
        other = "degraded" if healthy else "healthy_throughout"
        corrected = self._corrected(claim, status_summary=other)
        if corrected:
            note += f" A claim that it was {other.replace('_', ' ')} would ship."
        return self._absent(note, corrected, claim, facts, None if healthy else {
            "ts": samples[-1]["ts"], "service": service, "status": 503, "detail": {}})

    def _absent(self, note: str, corrected, claim: dict, facts: dict, record: dict | None) -> dict:
        """The evidence says something else, or the run never looked at that time."""
        at = self._outside_window(facts)
        return _note("change_claim" if corrected else "collect_evidence" if at else "different_evidence",
                     note + (self._widen(at) if at else ""), corrected_claim=corrected,
                     evidence_needed=record and {"output": claim["citations"][0], "record": record},
                     rerun={"window_must_include": at} if at else None)

    # ------------------------------------------------------------ root causes

    def _root_cause(self, claim: dict, facts: dict) -> dict:
        rule = RULES[facts["cause"]]({cid: self.outputs[cid] for cid in claim["citations"]})
        unmet = [f"{check.label}: {check.needed[0].lower()}{check.needed[1:]} (here: {check.observed})"
                 for check in rule.checks() if not check.ok]
        changes = rule.changes()
        if changes and agents.verify_claim(agents.Claim("", "-", "root_cause", claim["citations"], facts),
                                           apply_changes(self.outputs, changes)) is None:
            lines = ["It would ship if the evidence were different here:", *_in_words(changes)]
        else:
            changes, lines = [], ["It would ship only if all of this held:", *unmet]
        note = "\n- ".join(lines)
        if self.window:
            note += f"\nThis run only looked at {self.window[0]} to {self.window[1]}. A longer window could settle it."
        supported = self._supported_cause()
        return _note("collect_evidence" if self.window else "different_evidence",
                     "\n".join([note, *self._also(supported)]), unmet_checks=unmet,
                     evidence_changes=[{key: value for key, value in change._asdict().items()
                                        if key != "series" or value} for change in changes],
                     corrected_claim=supported)

    def _supported_cause(self) -> dict | None:
        """The cause this run's evidence does establish, if there is one."""
        return next((claim for cause, rule in RULES.items() if (claim := self._corrected(
            {"kind": "root_cause", "citations": sorted(rule.sources), "facts": {"cause": cause}}))), None)

    @staticmethod
    def _also(supported: dict | None) -> list[str]:
        return [f"The cause this evidence does support: {RULES[supported['facts']['cause']].title}."] if supported else []


def _in_words(changes: list[Change]) -> list[str]:
    """One line per change, with neighboring readings that need the same value together."""
    lines = []
    for (output, series, _), group in itertools.groupby(
            changes, key=lambda c: (c.output, c.series, c.needed if c.series else c.at)):
        group = list(group)
        needed, now = group[0].needed, [change.now for change in group]
        if series:
            where = f"{series} at {_ids([change.at[11:16] for change in group])}"
            wanted = "no reading" if needed is None else number(needed)
            instead = (f"instead of {_ids(['none' if value is None else number(value) for value in now])}"
                       if any(value is not None for value in now) else
                       f"where there {'is' if len(now) == 1 else 'are'} none")
        else:
            where, wanted = f"{output} at {group[0].at[11:19]}", f"“{needed['msg']}”"
            instead = f"instead of “{now[0]['msg']}”" if now[0] else "which is not there"
        lines.append(f"{where}: {wanted}, {instead}")
    return lines


def _note(fix: str, condition: str, **details) -> dict:
    return {"fix": fix, "condition": condition, **{k: v for k, v in details.items() if v}}


def _ids(ids: list[str]) -> str:
    return ids[0] if len(ids) == 1 else f"{', '.join(ids[:-1])} and {ids[-1]}"


def _range(value: float, tolerance: float) -> list[float]:
    """Every number the verifier treats as equal to this one, rounded inwards
    to four digits so that both ends still pass."""
    if value == 0:
        return [0, 0]
    scale = 10 ** (3 - math.floor(math.log10(value)))
    low, high = math.ceil(value * (1 - tolerance) * scale), math.floor(value / (1 - tolerance) * scale)
    # An end that lands exactly on the limit can fail on floating-point error.
    low += not math.isclose(value, low / scale, rel_tol=tolerance)
    high -= not math.isclose(value, high / scale, rel_tol=tolerance)
    return [_whole(low / scale), _whole(high / scale)]


def _whole(value: float) -> float | int:
    return int(value) if value == int(value) else value


def _span(ends: list[float]) -> str:
    low, high = map(number, ends)
    return f"of exactly {low}" if low == high else f"between {low} and {high}"
