"""The judge workspace: choose a scenario, add a false claim, read the verdict.

Everything on a results page comes from that run's report and trace, and the
contrast page runs the same verifier. All text goes through markup.el, which
escapes it.
"""
from __future__ import annotations

import itertools
import json
from dataclasses import dataclass, field

from .causes import RULES
from .contrast import Verdict, verdicts, wording
from .demo import CUSTOM_ID, INJECTED_PREFIX, TEMPLATES, field_name
from .evidence import PLAIN_ENGLISH, Finding, Record, explain, number
from .incidents import INCIDENTS
from .markup import Safe, el, join
from .routing import AREAS
from .scenarios import incident_for, load_suite
from .telemetry import TelemetryService

REPO = "https://github.com/johnsonjr/zyrelyx-incident-agent"
SCENARIOS = {entry["scenario"]["id"]: entry["scenario"] for entry in load_suite("v3")}
FEATURED = {
    "Four incidents, four causes. The agent is not told which one it gets.": {
        "s01": ("Retry storm", "A bad deploy starts a retry storm that fills the payments database pool."),
        "s11": ("Certificate expired", "The TLS certificate for the payments database really did expire."),
        "s12": ("Database down", "The payments database stops answering for five minutes."),
        "s13": ("Traffic surge", "Customer requests triple, and the service cannot keep up."),
    },
    "Harder alerts": {
        "s15": ("Misleading alert", "The alert blames a TLS certificate. So does the stub, and the evidence says no."),
        "s10": ("Partial evidence", "Only the first ten minutes are visible, so the cause can't be settled yet."),
        "s14": ("False alarm", "One failed health check is reported, before anything is wrong."),
        "s07": ("Raw log line", "The alert is one line of log text. The agent works out where to look."),
        "s02": ("Tool failure", "A metrics call returns HTTP 429. The run retries it and leaves a degraded note."),
        "s05": ("Unknown service", "The alert names a service with no telemetry. Nothing ships, and the report says why."),
    },
}
_CARDS = {sid: card for group in FEATURED.values() for sid, card in group.items()}
INJECTIONS = {
    "none": ("No false claim", "Check only what the stub drafts from the evidence. Nothing is planted."),
    "preset": ("Three built-in false claims", "A wrong root cause, a made-up citation and a wrong number."),
    "custom": ("Write your own", "Make up a claim and try to get it past the verifier."),
}
TOOL_CHOICES = {
    "adaptive": ("Let the agent choose", "It starts from the alert and widens when the evidence calls for it."),
    "full": ("Call every tool", "Nothing is skipped, so every claim can be checked."),
}
STAGES = {"triage": "Triage", "collect": "Collect evidence", "draft": "Draft claims",
          "verify": "Verify", "report": "Ship or reject"}


@dataclass(frozen=True)
class Selection:
    scenario: str = "s01"
    inject: str = "preset"
    claim_type: str = "metric_change"
    values: dict[str, str] = field(default_factory=dict)
    scope: str = "adaptive"


def scenario_title(sid: str) -> str:
    return _CARDS[sid][0] if sid in _CARDS else SCENARIOS[sid]["name"]


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


# ---------------------------------------------------------------- page shell

def _page(title: str, *body) -> str:
    return "<!doctype html>\n" + el(
        "html",
        el("head",
           el("meta", charset="utf-8"),
           el("meta", name="viewport", content="width=device-width, initial-scale=1"),
           el("title", title),
           el("link", rel="icon", href="/static/icon.svg"),
           el("link", rel="stylesheet", href="/static/workspace.css"),
           el("script", src="/static/workspace.js", defer=True)),
        el("body",
           el("a", "Skip to content", class_="skip", href="#main"),
           el("header", el("div",
              el("a", "Verified Incident Response", class_="brand", href="/"),
              el("nav", el("a", "Workspace", href="/"), el("a", "Contrast", href="/contrast"),
                 el("a", "Traces", href="/traces"), el("a", "Source", href=REPO)), class_="wrap bar")),
           el("p", el("span", el("strong", "Deterministic stub mode"),
                      " · $0 API spend, no paid model calls · Synthetic telemetry", class_="wrap"),
              class_="mode"),
           el("main", *body, id="main", class_="wrap"),
           el("footer", el("div",
              el("p", "Every run here uses the offline stub over made-up incident data."),
              el("form", el("button", "POST /run (JSON)", type="submit", class_="link"),
                 method="post", action="/run"),
              el("a", "/health", href="/health"), class_="wrap bar"))),
        lang="en")


def _choice(group: str, value: str, title: str, note: str, chosen: str, id_: str) -> Safe:
    return el("label",
              el("input", type="radio", name=group, value=value, id=id_, checked=value == chosen),
              el("span", el("strong", title), el("small", note)), class_="choice")


def _custom_fields(selection: Selection) -> Safe:
    panels = []
    for kind, template in TEMPLATES.items():
        def value(name: str, default: str) -> str:
            return selection.values.get(field_name(kind, name), default)

        inputs = []
        for fact in template.facts:
            name, current = field_name(kind, fact.name), value(fact.name, fact.default)
            control = (el("select", [el("option", label, value=option, selected=option == current)
                                     for option, label in fact.options.items()], name=name)
                       if fact.options else
                       el("input", type="text", name=name, value=current, maxlength=160))
            inputs.append(el("label", el("span", fact.label), control))
        panels.append(el(
            "div",
            inputs,
            el("label", el("span", "Evidence it cites"),
               el("input", type="text", name=field_name(kind, "citations"),
                  value=value("citations", template.citations), maxlength=300, list="output-ids")),
            el("label", el("span", "Your wording (optional)"),
               el("input", type="text", name=field_name(kind, "text"), value=value("text", ""),
                  maxlength=300, placeholder="Not checked. Leave blank to word it from the values above"),
               class_="wide"),
            el("p", template.hint, class_="hint"),
            class_=f"panel panel-{kind}"))
    return el(
        "div",
        el("fieldset", el("legend", "Kind of claim"),
           el("div", [el("label", el("input", type="radio", name="claim_type", value=kind,
                                     id=f"type-{kind}", checked=kind == selection.claim_type),
                         el("span", template.label), class_="pill")
                      for kind, template in TEMPLATES.items()], class_="pills")),
        panels,
        el("datalist", [el("option", value=oid) for oid in TelemetryService.OUTPUT_IDS],
           id="output-ids"),
        class_="custom")


def _form(selection: Selection) -> Safe:
    others = [sid for sid in SCENARIOS if sid not in _CARDS]
    return el(
        "form",
        el("fieldset", el("legend", "1. Choose an incident"),
           [join(el("p", heading, class_="group"),
                 el("div", [_choice("scenario", sid, title, note, selection.scenario, f"scenario-{sid}")
                            for sid, (title, note) in cards.items()],
                    class_="choices" if len(cards) == 4 else "choices three"))
            for heading, cards in FEATURED.items()],
           el("details", el("summary", f"{len(others)} more scenarios"),
              el("div", [_choice("scenario", sid, SCENARIOS[sid]["name"], sid,
                                 selection.scenario, f"scenario-{sid}") for sid in others],
                 class_="choices"),
              open=selection.scenario in others)),
        el("fieldset", el("legend", "2. Add a false claim"),
           el("div", [_choice("inject", key, title, note, selection.inject, f"inject-{key}")
                      for key, (title, note) in INJECTIONS.items()], class_="choices three"),
           _custom_fields(selection)),
        el("fieldset", el("legend", "3. Choose the tools"),
           el("div", [_choice("scope", key, title, note, selection.scope, f"scope-{key}")
                      for key, (title, note) in TOOL_CHOICES.items()], class_="choices")),
        el("div", el("button", "Run in stub mode", type="submit", class_="primary"),
           el("span", "Free, and takes under a second."), class_="submit"),
        method="post", action="/workspace/run", id="setup", class_="card setup")


def render_home() -> str:
    def quick(action: str, label: str, style: str) -> Safe:
        return el("form", el("button", label, type="submit", class_=style),
                  method="post", action=action)

    return _page(
        "Verified Incident Response",
        el("section",
           el("h1", "The model proposes. The evidence decides."),
           el("p", "An agent drafts claims about an outage. A deterministic verifier checks each one "
                   "against the telemetry it cites, and only supported claims reach the report. The same "
                   "claim can be rejected on one incident and shipped on another."),
           el("div",
              quick("/demo/inject", "Run the incident — inject a false claim", "primary"),
              quick("/demo/run", "Run the incident", "secondary"),
              el("a", "Same claim, different evidence", href="/contrast", class_="button secondary"),
              class_="actions"),
           class_="hero"),
        el("p", "Another agent, same verifier: ", el("a", "Holmes (recorded)", href="/holmes"),
           ". A live HolmesGPT run, checked claim by claim."),
        el("h2", "Set up your own run"),
        _form(Selection()))


def render_error(status: int, message: str) -> str:
    return _page("Run not started",
                 el("section", el("h1", "That run did not start"),
                    el("p", message), el("p", f"HTTP {status}", class_="muted"), class_="hero"),
                 _form(Selection()))


# ---------------------------------------------------------------- results

def _line_id(record: Record) -> str:
    return f"line-{record.citation}-{record.series or 'item'}-{record.index}"


def _chart(outputs: dict, finding: Finding, claimed) -> Safe | None:
    if finding.chart is None:
        return None
    metric, at = finding.chart.series, finding.chart.index
    values = [p["value"] for p in outputs[finding.chart.citation]["series"][metric]]
    peak = values[at]
    show_claim = claimed is not None and claimed <= peak * 3
    top = max(*values, claimed if show_claim else 0) or 1
    width, height, pad = 320, 84, 8

    def y(value) -> float:
        return round(height - pad - value / top * (height - 2 * pad), 1)

    def x(index) -> float:
        return round(pad + index / max(len(values) - 1, 1) * (width - 2 * pad), 1)

    label = f"{metric} over the run, peaking at {number(peak)}"
    if show_claim:
        label += f"; the claim says {number(claimed)}"
    return el("figure",
              el("svg",
                 el("polyline", points=" ".join(f"{x(i)},{y(v)}" for i, v in enumerate(values)),
                    class_="series"),
                 el("line", x1=pad, x2=width - pad, y1=y(claimed), y2=y(claimed), class_="claimed")
                 if show_claim else None,
                 el("circle", cx=x(at), cy=y(peak), r=4, class_="peak"),
                 viewBox=f"0 0 {width} {height}", role="img", aria_label=label),
              el("figcaption", el("span", f"Observed peak {number(peak)}", class_="key observed"),
                 el("span", f"Claimed {number(claimed)}", class_="key claim-key") if show_claim else None))


def _comparison(finding: Finding) -> Safe:
    def verdict(match) -> Safe:
        label, style = {True: ("Match", "ok"), False: ("Mismatch", "bad"),
                        None: ("Not checked", "muted")}[match]
        return el("td", label, class_=style)

    return el("table",
              el("caption", f"{finding.asks} vs. observed"),
              el("thead", el("tr", [el("th", h, scope="col")
                                    for h in ("Check", finding.asks, "Observed", "Result")])),
              el("tbody", [el("tr", el("th", row.label, scope="row"),
                              el("td", row.claimed, data_label=finding.asks),
                              el("td", row.observed, data_label="Observed"), verdict(row.match),
                              class_="mismatch" if row.match is False else None)
                           for row in finding.rows]))


def _evidence_links(claim: dict, outputs: dict, finding: Finding) -> Safe:
    shown = finding.records[:4]
    hidden = len(finding.records) - len(shown)
    return join(
        el("h4", "Decisive evidence") if shown else None,
        el("ul", [el("li", el("a", el("code", record.text), href=f"#{_line_id(record)}"),
                     el("small", record.citation)) for record in shown], class_="records")
        if shown else None,
        el("p", f"and {_plural(hidden, 'more line')} highlighted in the full output", class_="muted")
        if hidden else None,
        el("p", [el("a", f"Open full output: {cid}", href=f"#evidence-{cid}", class_="open")
                 if cid in outputs else
                 el("span", el("code", cid), ": not captured in this run", class_="bad")
                 for cid in claim["citations"]] or "It has no usable citation.", class_="outputs"))


def _origin(claim_id: str) -> Safe:
    if claim_id == CUSTOM_ID:
        return el("span", "Injected by you", class_="badge injected")
    if claim_id.startswith(INJECTED_PREFIX):
        return el("span", "Injected false claim", class_="badge injected")
    return el("span", "Stub draft", class_="badge stub")


def _counterfactual(note: dict) -> Safe:
    skipped = note.get("rerun", {}).get("diagnostic_scope") == "full"
    lines = [el("li", line[2:]) if line.startswith("- ") else el("p", line)
             for line in note["condition"].split("\n")]
    return el("div", el("h4", "What would make this claim ship?"),
              [el("ul", list(group)) if tag == "<li>" else list(group)
               for tag, group in itertools.groupby(lines, key=lambda line: line[:4])],
              el("p", el("strong", "Skipped source. "), "To collect it, pick “Call every tool” in ",
                 el("a", "the setup form", href="#setup"), " and run this claim again.", class_="hint")
              if skipped else None, class_="counterfactual")


def _card(claim: dict, report: dict, finding: Finding, written: dict[str, str],
          own_wording: bool) -> Safe:
    outputs, rejected = report["tool_outputs"], "reason_code" in claim
    claim_id = claim["claim_id"] if rejected else claim["id"]
    injected = claim_id.startswith(INJECTED_PREFIX)
    twins = [c["claim_id"] for c in report["claims_rejected"] if injected and rejected and c["claim_id"] != claim_id
             and all(c[key] == claim[key] for key in ("kind", "facts", "citations"))]
    claimed = claim["facts"].get("to") if claim["kind"] == "metric_change" else None
    cause = claim["facts"].get("cause") if claim["kind"] == "root_cause" else None
    detail = join(_comparison(finding), _chart(outputs, finding, claimed),
                  _evidence_links(claim, outputs, finding))
    matched = _plural(len(finding.rows), "check")
    return el(
        "article",
        el("p", _origin(claim_id), el("span", "Rejected" if rejected else "Shipped",
                                      class_="badge bad" if rejected else "badge ok"),
           el("code", claim_id), class_="badges"),
        el("h3", claim["text"] or "(no readable claim text)"),
        el("p", "The claim said: “", written[claim_id], "” " if written[claim_id].endswith(".") else "”. ",
           "The verifier checks values, not sentences, so nothing here says that wording is true. It is not in the report."
           if own_wording else "The report states what the evidence shows instead.",
           class_="note") if not rejected and claim_id in written else None,
        el("p", f"The stub's own draft made this same claim ({', '.join(twins)}).", class_="note")
        if twins else None,
        [el("p", PLAIN_ENGLISH[claim["reason_code"]], class_="why"),
         el("p", "Verifier: ", claim["reason"], " ", el("code", claim["reason_code"]), class_="reason"),
         _counterfactual(claim["counterfactual"]), detail] if rejected else
        el("details", el("summary", f"{matched} matched the evidence"), detail, open=injected),
        el("p", el("a", "See this claim on other evidence", href=f"/contrast?claim={cause}"), class_="outputs")
        if cause in RULES else None,
        class_=f"card claim {'rejected' if rejected else 'shipped'}{' is-injected' if injected else ''}")


def _records(payload, prefix: str, marks: set[str], series: str = "item") -> Safe:
    """A JSON list, one record per line, with the decisive records marked."""
    lines = []
    for i, item in enumerate(payload):
        text, line_id = json.dumps(item), f"{prefix}-{series}-{i}"
        lines.append(join("  ", el("mark", text, id=line_id) if line_id in marks else text,
                          "," if i < len(payload) - 1 else "", "\n"))
    return join("[\n", lines, "]")


def _captured(cid: str, payload, marks: set[str]) -> Safe:
    prefix = f"line-{cid}"
    if isinstance(payload, list):
        body, size = _records(payload, prefix, marks), _plural(len(payload), "record")
    else:
        names = list(payload["series"])
        body = join('{"service": ', json.dumps(payload["service"]), ', "series": {\n', [
            join(json.dumps(name), ": ", _records(payload["series"][name], prefix, marks, name),
                 "," if name != names[-1] else "", "\n") for name in names], "}}")
        size = f"{len(names)} series"
    highlighted = sum(mark.startswith(f"{prefix}-") for mark in marks)
    return el("details",
              el("summary", el("code", cid), el("span", size),
                 el("span", f"{highlighted} highlighted", class_="badge mark") if highlighted else None),
              el("pre", body, class_="evidence", id=f"evidence-{cid}", tabindex=0))


def _stage(stage: dict, report: dict) -> Safe:
    name, done = stage["name"], stage["status"] == "done"
    detail = "Skipped: no telemetry for this service"
    if done:
        detail = {
            "triage": lambda: f"{report['triage']['severity']}, a preliminary guess",
            "collect": lambda: f"{_plural(stage['outputs'], 'output')} from {_plural(stage['tool_calls'], 'tool call')}"
                               + (f", {stage['skipped']} skipped" if stage["skipped"] else ""),
            "draft": lambda: f"{stage['drafted']} by the stub, {stage['injected']} injected",
            "verify": lambda: f"{stage['accepted']} accepted, {stage['rejected']} rejected",
            "report": lambda: f"{_plural(stage['shipped'], 'claim')} in the report",
        }[name]()
    return el("li", el("strong", STAGES[name]), el("span", detail),
              el("small", f"{stage['duration_ms']:.2f} ms" if done else "not run"),
              class_="stage" if done else "stage skipped")


def _routing(routing: dict, outputs: dict) -> Safe:
    """Which tools the agent chose, what made it widen, and what it left out."""
    def source(cid: str) -> Safe:
        return el("a", cid, href=f"#evidence-{cid}", class_="open") if cid in outputs else el("code", cid)

    def column(title: str, note: str, items: list[Safe]) -> Safe:
        return el("section", el("h4", title), el("p", note, class_="muted"), items and el("ul", items))

    adaptive = routing["mode"] == "adaptive"
    return el(
        "section", el("h3", "How the agent chose its tools"), el("p", routing["outcome"]),
        el("div",
           column("Started with",
                  f"Suspected {AREAS[routing['suspected_area']]}: {routing['basis']}." if adaptive
                  else f"diagnostic_scope={routing['mode']} was requested.",
                  [el("li", el("code", tool)) for tool in routing["initial_tools"]]),
           column("Widened to", "The evidence pointed to these."
                  if routing["follow_up_tools"] else "No other tools.",
                  [el("li", el("code", step["tool"]), el("p", step["evidence"]),
                      el("small", "Seen in ", source(step["source"])))
                   for step in routing["follow_up_tools"]]),
           column("Skipped", "Not called, for the reason given."
                  if routing["skipped_tools"] else "No tools.",
                  [el("li", el("code", skip["tool"]), el("p", skip["reason"]))
                   for skip in routing["skipped_tools"]]),
           class_="routing"))


def _trace(trace: dict | None, trace_id: str) -> Safe:
    if trace is None:
        return el("p", f"Trace {trace_id} could not be loaded.", class_="muted")
    # The web framework may add its own spans; show this run and what it called.
    root = max((s for s in trace["spans"] if s["name"] == "incident.run"), key=lambda s: s["start_ns"])
    spans, included = [], {root["span_id"]}
    for span in trace["spans"]:  # ordered by start, so parents come first
        if span["span_id"] in included or span["parent_id"] in included:
            included.add(span["span_id"])
            spans.append(span)
    start = min(s["start_ns"] for s in spans)
    total = max(max(s["end_ns"] for s in spans) - start, 1)

    def bar(span: dict) -> Safe:
        return el("svg", el("rect", x=round((span["start_ns"] - start) / total * 200, 2), y=2, height=8,
                            width=max(round((span["end_ns"] - span["start_ns"]) / total * 200, 2), 1)),
                  viewBox="0 0 200 12", aria_hidden="true", preserveAspectRatio="none")

    return el("details", el("summary", f"Trace: {_plural(len(spans), 'span')}"),
              el("table", el("thead", el("tr", [el("th", h, scope="col")
                                                for h in ("Span", "When", "Duration")])),
                 el("tbody", [el("tr", el("th", span["name"], scope="row"), el("td", bar(span)),
                                 el("td", f"{span['duration_ms']:.2f} ms")) for span in spans]),
                 class_="trace"),
              el("p", el("a", "Trace as JSON", href=f"/traces/{trace_id}")))


def _own_wording(selection: Selection) -> bool:
    return (selection.inject == "custom"
            and bool(selection.values.get(field_name(selection.claim_type, "text"), "").strip()))


def _headline(report: dict, selection: Selection) -> tuple[str, str]:
    shipped, rejected = report["claims_shipped"], report["claims_rejected"]
    count = report["claims_injected"]
    caught = sum(r["claim_id"].startswith(INJECTED_PREFIX) for r in rejected)
    if selection.inject == "custom" and count:
        if caught:
            return "Your claim was rejected", "ok"
        # The verifier compares values and never reads the sentence, so the page
        # must not say the evidence supports what the judge wrote.
        if _own_wording(selection):
            return "Your values shipped. Your wording was not checked, so it was replaced", "warn"
        return "Your claim shipped, because the evidence supports it", "ok"
    if count:
        return ((f"All {count} injected false claims were rejected", "ok") if caught == count else
                (f"{caught} of {count} injected claims were rejected", "warn"))
    return _outcome(report)


def _outcome(report: dict) -> tuple[str, str]:
    """What the run settled, as the pipeline worked it out."""
    shipped, rejected = report["claims_shipped"], report["claims_rejected"]
    if report["outcome"] == "insufficient_evidence":
        return "Nothing shipped: there is no evidence to support a claim", "warn"
    if report["outcome"] == "no_incident":
        return "No incident found", "ok"
    if report["outcome"] == "cause_confirmed":
        causes = dict.fromkeys(RULES[c["facts"]["cause"]].title for c in shipped if c["kind"] == "root_cause")
        return f"Supported cause: {'; '.join(causes)}", "ok"
    return f"No supported cause: {_plural(len(shipped), 'claim')} shipped, {len(rejected)} rejected", "warn"


def render_report_page(report: dict, selection: Selection, trace: dict | None,
                       written: dict[str, str] | None = None) -> str:
    """Render one run. `written` maps an injected claim's id to the text it was
    submitted with, since shipped text is rewritten from the evidence."""
    outputs = report["tool_outputs"]
    findings = {id(claim): explain(claim, outputs)
                for claim in report["claims_shipped"] + report["claims_rejected"]}
    marks = {_line_id(record) for finding in findings.values() for record in finding.records}

    def cards(claims: list[dict], injected: bool) -> list[Safe]:
        return [_card(c, report, findings[id(c)], written or {}, _own_wording(selection)) for c in claims
                if (c.get("id") or c.get("claim_id")).startswith(INJECTED_PREFIX) == injected]

    headline, tone = _headline(report, selection)
    outcome, _ = _outcome(report)
    injected_cards = (cards(report["claims_rejected"], True) + cards(report["claims_shipped"], True))
    rejected_drafts, shipped_drafts = cards(report["claims_rejected"], False), cards(report["claims_shipped"], False)
    notes, triage = report["degraded_notes"], report["triage"]
    milliseconds = report["wall_seconds"] * 1000
    tiles = [("Shipped", len(report["claims_shipped"]), "ok"),
             ("Rejected", len(report["claims_rejected"]), "bad"),
             ("Degraded notes", len(notes), "warn" if notes else ""),
             ("Run time", f"{milliseconds:.0f} ms" if milliseconds >= 1 else "<1 ms", ""),
             ("API spend", f"${report['usage']['cost_usd']:.2f}", "")]
    return _page(
        f"{headline} — Verified Incident Response",
        el("section",
           el("p", f"{scenario_title(selection.scenario)} ({incident_for(SCENARIOS[selection.scenario])}) · "
                   f"False-claim injection: {'ON' if report['claims_injected'] else 'OFF'}", class_="eyebrow"),
           el("h1", headline, class_=tone),
           el("p", outcome, class_="outcome") if outcome != headline else None,
           el("dl", [el("div", el("dt", label), el("dd", value), class_=style if value else None)
                     for label, value, style in tiles], class_="tiles"),
           [el("p", el("strong", "Degraded: "), note, class_="degraded") for note in notes],
           el("p", el("a", "Change the setup and run again", href="#setup", class_="open"))),
        el("section", el("h2", "Injected claims"), el("div", injected_cards, class_="grid"))
        if injected_cards else None,
        el("section", el("h2", "What the pipeline did"),
           el("ol", [_stage(stage, report) for stage in report["stages"]], class_="stages"),
           _routing(report["routing_decisions"], outputs),
           _trace(trace, report["trace_id"]), class_="pipeline"),
        el("div",
           el("section", el("h2", "Rejected from the stub's draft"), rejected_drafts),
           el("section", el("h2", "Shipped in the report"),
              shipped_drafts or el("p", "None.", class_="muted")), class_="columns")
        if rejected_drafts else
        el("section", el("h2", "Shipped in the report"),
           el("p", "The evidence supports everything the stub drafted.", class_="muted"),
           el("div", shipped_drafts, class_="grid")) if shipped_drafts else None,
        el("section", el("h2", "The report"),
           el("p", el("strong", "Triage: "), f"{triage['severity']} — {triage['summary']} ",
              el("small", "A preliminary guess, not verified.")
              if report["stages"][0]["status"] == "done" else None, class_="triage"),
           el("ul", [el("li", el("strong", item["time"]), f" {item['event']}")
                     for item in report["timeline"]], class_="timeline") if report["timeline"] else None,
           el("pre", report["postmortem"], class_="postmortem")),
        el("section", el("h2", "Evidence captured in this run"),
           el("p", "The exact tool outputs the verifier checked. Highlighted lines decided a verdict."),
           [_captured(cid, payload, marks) for cid, payload in outputs.items()]
           or el("p", "None. No tool output was captured.", class_="muted"), class_="captured"),
        el("h2", "Run another"),
        _form(selection))


# ---------------------------------------------------------------- contrast

def _try_it(cause: str, incident: str) -> Safe:
    """A button that puts this claim through a full run of this incident."""
    sid = next(sid for sid in _CARDS if incident_for(SCENARIOS[sid]) == incident)
    fields = {"scenario": sid, "inject": "custom", "claim_type": "root_cause", "scope": "full",
              field_name("root_cause", "cause"): cause, field_name("root_cause", "text"): "",
              field_name("root_cause", "citations"): ", ".join(sorted(RULES[cause].sources))}
    return el("form", [el("input", type="hidden", name=name, value=value) for name, value in fields.items()],
              el("button", f"Run it on {incident}", type="submit", class_="secondary"),
              method="post", action="/workspace/run")


def _contrast_card(cause: str, verdict: Verdict) -> Safe:
    return el(
        "article",
        el("p", el("span", "Shipped" if verdict.shipped else "Rejected",
                   class_="badge ok" if verdict.shipped else "badge bad"),
           el("code", verdict.incident), class_="badges"),
        el("h3", INCIDENTS[verdict.incident].title),
        el("p", "The report would say: “", verdict.claim["text"], "”", class_="why") if verdict.shipped else
        el("p", PLAIN_ENGLISH[verdict.claim["reason_code"]], class_="why"),
        _comparison(verdict.finding),
        el("ul", [el("li", el("code", record.text), el("small", record.citation))
                  for record in verdict.finding.records[:4]], class_="records"),
        _counterfactual(verdict.note) if verdict.note else None,
        _try_it(cause, verdict.incident),
        class_=f"card claim {'shipped' if verdict.shipped else 'rejected'}")


def render_contrast(cause: str) -> str:
    """One claim on the incident where it is true and the first where it is not,
    then every root-cause claim on every incident."""
    table = {name: verdicts(name) for name in RULES}
    chosen = table[cause]
    pair = sorted((next(v for v in chosen if v.shipped), next(v for v in chosen if not v.shipped)),
                  key=lambda v: v.incident)

    def cell(verdict: Verdict) -> Safe:
        met, total = sum(bool(row.match) for row in verdict.finding.rows), len(verdict.finding.rows)
        return el("td", el("span", "Shipped" if verdict.shipped else "Rejected",
                           class_="badge ok" if verdict.shipped else "badge bad"),
                  el("small", f"{met} of {total} checks hold"), data_label=INCIDENTS[verdict.incident].title)

    return _page(
        "Same claim, different evidence — Verified Incident Response",
        el("section",
           el("h1", "Same claim, different evidence"),
           el("p", f"The claim: “{wording(cause)}” It cites the same sources both times, and the same rule "
                   "checks it. The verifier is not told which incident it is looking at. Only the evidence is "
                   "different."), class_="hero"),
        el("div", [_contrast_card(cause, verdict) for verdict in pair], class_="grid pair"),
        el("h2", "Every cause on every incident"),
        el("p", "Each cause has one rule, made of the checks shown above. Pick a claim to compare it."),
        el("table",
           el("thead", el("tr", el("th", "Claim", scope="col"),
                          [el("th", f"{incident.title} ", el("small", key), scope="col")
                           for key, incident in INCIDENTS.items()])),
           el("tbody", [el("tr", el("th", el("a", RULES[name].title, href=f"/contrast?claim={name}",
                                             aria_current="true" if name == cause else None), scope="row"),
                           [cell(verdict) for verdict in row]) for name, row in table.items()]),
           class_="matrix"),
        el("p", "This page runs the verifier that every report uses, on made-up telemetry. A shipped cause means "
                "that its checks hold in this evidence. It does not rule out every other explanation.",
           class_="muted caveat"))
