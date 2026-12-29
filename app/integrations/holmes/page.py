"""The workspace page "Holmes (recorded)": a saved answer and the verdict on each of its claims.

Showing it runs the verifier and nothing else: no agent, no model, no network.
"""
from __future__ import annotations

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse

from app.evidence import PLAIN_ENGLISH, Finding, explain
from app.markup import Safe, el, join
from app.workspace import (_captured, _chart, _comparison, _counterfactual, _evidence_links, _line_id, _page,
                           _plural)

from . import recording
from .evidence import captured

router = APIRouter()


def _saved() -> dict[str, Path]:
    """Recordings by name: the latest live run first, the synthetic sample last."""
    paths = sorted(recording.FOLDER.glob("*.json"), reverse=True)
    return {path.stem: path for path in sorted(paths, key=lambda path: path == recording.SAMPLE)}


@router.get("/holmes", response_class=HTMLResponse)
def holmes(name: Annotated[str | None, Query(alias="recording")] = None):
    saved = _saved()
    name = name or next(iter(saved))
    if name not in saved:
        raise HTTPException(404, "There is no such recording.")
    return render(recording.load(saved[name]), name, list(saved))


def render(source: dict, name: str, names: list[str]) -> str:
    verdicts, outputs = recording.check(source), captured()
    opened = {oid: outputs[oid] for oid in verdicts["evidence_opened"]}
    shipped, rejected, live = verdicts["shipped"], verdicts["rejected"], source["run"] is not None
    findings = {claim["claim_id"]: explain(claim, opened) for claim in shipped + rejected}
    marks = {_line_id(record) for finding in findings.values() for record in finding.records}

    def cards(claims: list[dict]) -> Safe | list[Safe]:
        return [_card(claim, opened, findings[claim["claim_id"]], live) for claim in claims] or el(
            "p", "None.", class_="muted")

    tiles = [("Claims", len(shipped) + len(rejected), ""), ("Shipped", len(shipped), "ok"),
             ("Rejected", len(rejected), "bad"), ("Evidence opened", f"{len(opened)} of {len(outputs)}", "")]
    return _page(
        "Holmes (recorded) — Verified Incident Response",
        el("section",
           el("p", f"Holmes (recorded) · {source['incident']}", class_="eyebrow"),
           el("h1", "Holmes proposes, the evidence decides"),
           el("p", "HolmesGPT is an open-source SRE agent. It can read only this incident's captured evidence. "
                   "Its findings go through the same verifier as every other claim here."),
           class_="hero"),
        el("p", el("strong", f"Shown here: {source['label']}. "), recording.describe_run(source["run"]),
           class_="card" if live else "degraded"),
        el("p", "Recordings: ", [join(el("a", other, href=f"/holmes?recording={other}",
                                         aria_current="page" if other == name else None), " ") for other in names])
        if len(names) > 1 else None,
        el("dl", [el("div", el("dt", label), el("dd", value), class_=style or None) for label, value, style in tiles],
           class_="tiles"),
        el("div",
           el("section", el("h2", "Rejected"), cards(rejected)),
           el("section", el("h2", "Shipped"), cards(shipped)), class_="columns"),
        el("section", el("h2", "Evidence Holmes opened"),
           el("p", "The exact outputs the verifier checked. Highlighted lines decided a verdict. "
                   f"Never opened: {', '.join(verdicts['evidence_not_opened']) or 'none'}."),
           [_captured(oid, output, marks) for oid, output in opened.items()], class_="captured"),
        el("section", el("h2", "The answer, word for word"),
           el("p", "Text outside the claims list is kept here, but it is not checked and never ships."),
           el("details", el("summary", "Open the answer"),
              el("pre", source["answer"], class_="evidence", tabindex=0)), class_="captured"))


def _card(claim: dict, opened: dict, finding: Finding, live: bool) -> Safe:
    rejected = "reason_code" in claim
    claimed = claim["facts"].get("to") if claim["kind"] == "metric_change" else None
    detail = join(_comparison(finding), _chart(opened, finding, claimed), _evidence_links(claim, opened, finding))
    return el(
        "article",
        el("p", el("span", "Holmes" if live else "Synthetic", class_="badge"),
           el("span", "Rejected", class_="badge bad") if rejected else el("span", "Shipped", class_="badge ok"),
           el("code", claim["claim_id"]), class_="badges"),
        el("h3", claim["text"] or "(no readable claim text)"),
        [el("p", PLAIN_ENGLISH[claim["reason_code"]], class_="why"),
         el("p", "Verifier: ", claim["reason"], " ", el("code", claim["reason_code"]), class_="reason"),
         _counterfactual(claim["counterfactual"]), detail] if rejected else
        [el("p", "The claim said: “", claim["claimed_text"], "” The report states what the evidence shows instead.",
            class_="note"),
         el("details", el("summary", f"{_plural(len(finding.rows), 'check')} matched the evidence"), detail)],
        class_=f"card claim {'rejected' if rejected else 'shipped'}")
