"""The workspace page "Holmes (recorded)": a saved answer and the verdict on each of its claims.

Showing it runs the verifier and nothing else: no agent, no model, no network.
"""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse

from app.demo import FALSE_CLAIMS, INJECTED_PREFIX
from app.evidence import PLAIN_ENGLISH, Finding, explain
from app.markup import Safe, el, join
from app.workspace import (_captured, _chart, _comparison, _counterfactual, _evidence_links, _line_id, _page,
                           _plural)

from . import recording
from .evidence import captured

router = APIRouter()


def _saved() -> dict[str, dict]:
    """Recordings by name: the latest live run first, the synthetic sample last."""
    paths = sorted(recording.FOLDER.glob("*.json"), reverse=True)
    return {path.stem: recording.load(path) for path in sorted(paths, key=lambda path: path == recording.SAMPLE)}


@router.get("/holmes", response_class=HTMLResponse)
def holmes(name: Annotated[str | None, Query(alias="recording")] = None, planted: bool = False):
    saved = _saved()
    name = name or next(iter(saved))
    if name not in saved:
        raise HTTPException(404, "There is no such recording.")
    return render(saved, name, planted)


def render(saved: dict[str, dict], name: str, planted: bool) -> str:
    source, outputs = saved[name], captured()
    live = source["run"] is not None
    planted = planted and live  # the sample already has claims that get rejected
    verdicts = recording.check(source, FALSE_CLAIMS if planted else ())
    opened = {oid: outputs[oid] for oid in verdicts["evidence_opened"]}
    findings = {claim["claim_id"]: explain(claim, opened) for claim in verdicts["shipped"] + verdicts["rejected"]}
    marks = {_line_id(record) for finding in findings.values() for record in finding.records}

    def cards(decision: str, ours: bool) -> list[Safe]:
        return [_card(claim, opened, findings[claim["claim_id"]], "Holmes" if live else "Synthetic")
                for claim in verdicts[decision] if claim["claim_id"].startswith(INJECTED_PREFIX) == ours]

    shipped, rejected, caught = cards("shipped", False), cards("rejected", False), cards("rejected", True)
    tiles = [("Holmes's claims" if live else "Claims", len(shipped) + len(rejected), ""),
             ("Shipped", len(shipped), "ok"), ("Rejected", len(rejected), "bad"),
             ("Evidence opened", f"{len(opened)} of {len(outputs)}", "")]
    if planted:
        tiles.append(("Planted claims rejected", f"{len(caught)} of {len(FALSE_CLAIMS)}", "bad"))
    return _page(
        "Holmes (recorded) — Verified Incident Response",
        el("section",
           el("p", f"Holmes (recorded) · {source['incident']}", class_="eyebrow"),
           el("h1", "Holmes proposes, the evidence decides"),
           el("p", "HolmesGPT is an open-source SRE agent. It can read only this incident's captured evidence. "
                   "Its findings go through the same verifier as every other claim here."),
           class_="hero"),
        el("nav", [_option(other, saved[other], other == name) for other in saved],
           class_="choices", aria_label="Recordings"),
        el("dl", [el("div", el("dt", label), el("dd", value), class_=style or None) for label, value, style in tiles],
           class_="tiles"),
        el("div",
           el("section", el("h2", "Rejected"),
              rejected or el("p", "None of Holmes's claims. Each one matched the evidence it cites.", class_="muted"),
              _toggle(name, planted) if live else None, caught, cards("shipped", True)),
           el("section", el("h2", "Shipped"),
              el("p", "Report text, rebuilt from the evidence. The claim's own wording is under it, and only "
                      "its facts were checked." if shipped else "None.", class_="muted"), shipped), class_="columns"),
        el("section", el("h2", "Evidence Holmes opened"),
           el("p", "The exact outputs the verifier checked. Highlighted lines decided a verdict. "
                   f"Never opened: {', '.join(verdicts['evidence_not_opened']) or 'none'}."),
           [_captured(oid, output, marks) for oid, output in opened.items()], class_="captured"),
        el("section", el("h2", "The answer, word for word"),
           el("p", "Text outside the claims list is kept here, but it is not checked and never ships."),
           el("details", el("summary", "Open the answer"),
              el("pre", source["answer"], class_="evidence", tabindex=0)), class_="captured"))


def _option(name: str, source: dict, shown: bool) -> Safe:
    note = ("Holmes's answer was saved then. This page checks it again and calls no model." if source["run"]
            else recording.describe_run(None))
    return el("a", el("span", el("strong", "Shown here: " if shown else "Also recorded: ", recording.title(source)),
                      el("small", note)),
              href=f"/holmes?recording={name}", class_="choice", aria_current="page" if shown else None)


def _toggle(name: str, planted: bool) -> Safe:
    """Adds this app's registered false claims to Holmes's, or takes them away again."""
    return el(
        "form",
        el("p", el("strong", "Planted by this app, not by Holmes. "),
           "The verifier checked the claims below together with Holmes's.") if planted else
        el("p", el("strong", "Would it catch a false claim? "), "Add the ones this app plants in its own demo. "
           "The verifier then checks them together with Holmes's."),
        el("input", type="hidden", name="recording", value=name),
        None if planted else el("input", type="hidden", name="planted", value="1"),
        el("p", el("button", "Remove the planted claims" if planted else
                   f"Add {_plural(len(FALSE_CLAIMS), 'planted false claim')}", type="submit", class_="secondary"),
           class_="actions"),
        method="get", action="/holmes#planted", id="planted", class_="card claim")


def _card(claim: dict, opened: dict, finding: Finding, author: str) -> Safe:
    rejected, ours = "reason_code" in claim, claim["claim_id"].startswith(INJECTED_PREFIX)
    claimed = claim["facts"].get("to") if claim["kind"] == "metric_change" else None
    detail = join(_comparison(finding), _chart(opened, finding, claimed), _evidence_links(claim, opened, finding))
    return el(
        "article",
        el("p", el("span", "Planted, not from Holmes", class_="badge injected") if ours else
           el("span", author, class_="badge"),
           el("span", "Rejected", class_="badge bad") if rejected else el("span", "Shipped", class_="badge ok"),
           el("code", claim["claim_id"]), class_="badges"),
        el("h3", claim["text"] or "(no readable claim text)"),
        [el("p", PLAIN_ENGLISH[claim["reason_code"]], class_="why"),
         el("p", "Verifier: ", claim["reason"], " ", el("code", claim["reason_code"]), class_="reason"),
         _counterfactual(claim["counterfactual"]), detail] if rejected else
        [el("p", "Holmes wrote: “" if author == "Holmes" and not ours else "The claim said: “",
            claim["claimed_text"], "”", class_="note"),
         el("details", el("summary", f"{_plural(len(finding.rows), 'check')} matched the evidence"), detail)],
        class_=f"card claim {'rejected' if rejected else 'shipped'}{' is-injected' if ours else ''}")
