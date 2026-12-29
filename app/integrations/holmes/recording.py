"""Saved HolmesGPT answers, and the verifier's decision on every claim in them."""
from __future__ import annotations

import json
import re
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

from app import agents
from app.counterfactual import counterfactual

from .claims import QUESTION, is_garbled, read_answer
from .evidence import INCIDENT, TOOL, captured, digest

SYNTHETIC = "synthetic fixture, not a live Holmes run"
LIVE = "live Holmes run"
FOLDER = Path(__file__).parent / "recordings"  # what the workspace offers
SAMPLE = FOLDER / "synthetic_sample.json"
RUN_FIELDS = {"holmes_version", "model", "recorded_at", "model_calls", "cost_usd", "finish_reason"}


class RecordingError(ValueError):
    """Not a recording that can be checked against this app's evidence."""


def new(answer: str, evidence_opened: list[str], run: dict | None) -> dict:
    """`run` describes the live run, or is None for an answer that no agent gave."""
    return {"label": SYNTHETIC if run is None else LIVE, "incident": INCIDENT, "question": QUESTION, "run": run,
            "evidence_sha256": digest(captured()), "evidence_opened": evidence_opened, "answer": answer}


def load(path: Path) -> dict:
    try:
        recording = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as e:
        raise RecordingError(f"{path} could not be read: {e}") from e
    if problem := _problem(recording):
        raise RecordingError(f"{path} can't be checked: {problem}")
    return recording


def _problem(recording) -> str | None:
    if not isinstance(recording, dict):
        return "it is not a JSON object"
    run, opened, answer = (recording.get(key) for key in ("run", "evidence_opened", "answer"))
    if recording.get("label") != (SYNTHETIC if run is None else LIVE):
        return f'the label has to be "{LIVE}" with details of the run, or "{SYNTHETIC}" without'
    if run is not None and (not isinstance(run, dict) or not RUN_FIELDS <= run.keys()):
        return f"details of the run are missing: it needs {', '.join(sorted(RUN_FIELDS))}"
    outputs = captured()
    if recording.get("evidence_sha256") != digest(outputs):
        return "Holmes was given different evidence from what this app holds now"
    if not isinstance(opened, list) or not all(oid in list(outputs) for oid in opened):
        return "evidence_opened has to list the ids of captured outputs"
    if not isinstance(answer, str) or not answer.strip():
        return "Holmes gave no answer"
    if run is not None and run["finish_reason"] != "stop":
        return f"Holmes's answer is incomplete (finish reason: {run['finish_reason']})"
    if is_garbled(answer):
        return "Holmes's claims are not valid JSON"
    return None


def check(recording: dict, planted: Iterable[agents.Claim] = ()) -> dict:
    """The verifier's decision on each claim, from the evidence Holmes opened and no more.

    `planted` claims join Holmes's in the same call to the verifier. They keep
    their own ids, which is how the two are told apart.
    """
    outputs = captured()
    opened = {oid: outputs[oid] for oid in outputs if oid in recording["evidence_opened"]}
    unopened = dict.fromkeys((oid for oid in outputs if oid not in opened), "Holmes never opened it")
    answer = read_answer(recording["answer"])
    claims = [*answer.claims, *planted]
    wrote = {claim.id: claim.text for claim in claims}
    shipped, rejected = agents.verify_all(claims, opened, unopened)
    return {
        "label": recording["label"], "incident": recording["incident"], "run": recording["run"],
        "evidence_opened": list(opened), "evidence_not_opened": list(unopened),
        "shipped": [{"claim_id": claim.id, "text": claim.text, "claimed_text": wrote[claim.id], "kind": claim.kind,
                     "facts": claim.facts, "citations": claim.citations} for claim in shipped],
        "rejected": [{**claim, "counterfactual": _what_would_change(claim, opened, unopened)} for claim in rejected],
        "not_checked": answer.outside,
    }


def _what_would_change(claim: dict, opened: dict, unopened: dict) -> dict:
    skipped = [{"tool": TOOL, "reason": reason, "outputs": [oid]} for oid, reason in unopened.items()]
    note = counterfactual(claim, opened, {"initial_tools": [TOOL], "skipped_tools": skipped})
    # The note is worded for this app's own runs, where a wider scope collects more.
    if note.get("rerun", {}).pop("diagnostic_scope", None):
        note["condition"] = note["condition"].replace(
            'Rerun with diagnostic_scope "full", or collect', "Rerun Holmes and have it open")
    return note


def title(recording: dict) -> str:
    """What the recording is, in one line. Live runs always go through OpenRouter."""
    run = recording["run"]
    if run is None:
        return recording["label"]
    day = datetime.strptime(run["recorded_at"], "%Y-%m-%dT%H:%M:%SZ")
    return (f"live HolmesGPT {run['holmes_version']} run, {day:%b} {day.day}, {day.year}, "
            f"{run['model'].rsplit('/', 1)[-1]} via OpenRouter, ${run['cost_usd']:.4f}")


def describe_run(run: dict | None) -> str:
    if run is None:
        return "No agent or model was involved. The answer was written by hand, with wrong and uncited claims on purpose."
    return (f"HolmesGPT {run['holmes_version']} with {run['model']}, {run['recorded_at']}. "
            f"Model calls: {run['model_calls']}. Cost: ${run['cost_usd']:.4f}.")


def as_markdown(verdicts: dict) -> str:
    shipped, rejected = verdicts["shipped"], verdicts["rejected"]
    unopened = ", ".join(verdicts["evidence_not_opened"]) or "none"
    lines = [
        f"# Verified Holmes: {len(shipped)} of {len(shipped) + len(rejected)} claims shipped", "",
        f"**{verdicts['label']}**", "", describe_run(verdicts["run"]), "",
        f"Incident {verdicts['incident']}. Evidence opened: {', '.join(verdicts['evidence_opened']) or 'none'}. "
        f"Never opened: {unopened}.", "",
        "## Shipped", "", "The report text is rebuilt from the evidence. The claim's own wording is beside it.", "",
        "| Claim | In the report | As claimed | Evidence |", "| --- | --- | --- | --- |",
        *(f"| {claim['claim_id']} | {_plain(claim['text'])} | {_plain(claim['claimed_text'])} "
          f"| {', '.join(claim['citations'])} |" for claim in shipped), "",
        "## Rejected", "", "| Claim | As claimed | Why it was rejected | What would change the verdict |",
        "| --- | --- | --- | --- |",
        *(f"| {claim['claim_id']} | {_plain(claim['text'])} | `{claim['reason_code']}`: {_plain(claim['reason'])} "
          f"| {_plain(claim['counterfactual']['condition'])} |" for claim in rejected),
    ]
    if verdicts["not_checked"]:
        lines += ["", "## Not checked", "", "The answer also said this outside its claims:", "",
                  _plain(verdicts["not_checked"])]
    return "\n".join(lines) + "\n"


def _plain(text: str) -> str:
    """Model text on one line, with nothing in it that Markdown would act on."""
    return re.sub(r"([\\`*\[\]<>|~]|(?<!\w)_|_(?!\w)|(?<=\])\()", r"\\\1", " ".join(text.split()))
