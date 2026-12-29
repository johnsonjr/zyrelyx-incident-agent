"""Readable pages for the live evaluation: one per model and one comparing them."""
from __future__ import annotations

import re

from app.llm import LLMClient


def _plain(text) -> str:
    """Text a model may have written, made safe to show in Markdown."""
    return re.sub(r"([\\`*_\[\]<>|#])", r"\\\1", " ".join(str(text).split()))


def _note(text: str) -> list[str]:
    """What would make a claim ship. Some notes hold a list."""
    first, *rest = [line for line in text.splitlines() if line.strip()]
    return [f"  - To ship: {_plain(first)}",
            *(f"    - {_plain(line.removeprefix('- '))}" for line in rest)]


def _table(header: list[str], rows: list[list]) -> list[str]:
    return ["| " + " | ".join(header) + " |", "|" + "---|" * len(header),
            *("| " + " | ".join(str(cell) for cell in row) + " |" for row in rows)]


def _seconds(row: dict) -> float:
    return sum(call["seconds"] or 0 for call in row["calls"])


def _causes(row: dict) -> str:
    named = [f"`{cause}` {verdict}" for verdict in ("shipped", "rejected") for cause in row["causes"][verdict]]
    return ", ".join(named) or "none"


def _count(number: int, thing: str) -> str:
    return f"{number} {thing}{'' if number == 1 else 's'}"


def model_page(data: dict) -> str:
    rows, total = data["scenarios"], data["totals"]
    live = [row for row in rows if row["live"]]
    prices, limits = data["prices"]["usd_per_million"], data["settings"]["output_limits"]
    lines = [f"# Live evaluation: {data['model']}", "",
             f"**{data['status'].capitalize()}. The model answered {total['answered']} of "
             f"{_count(total['scenarios'], 'scenario')}, and {total['passed']} passed.** "
             f"Cost: ${total['cost_usd']:.4f}." + (f" {data['note']}" if data["note"] else ""), "",
             f"- Run from {data['started']} to {data['updated']}, commit `{data['commit']}`, code `{data['code']}`",
             f"- Reasoning effort: {data['settings']['reasoning_effort']}. Output limits: {limits['triage']:,} tokens for "
             f"triage and {limits['draft']:,} for the draft. Time limit: {data['settings']['call_seconds']:g} s a call",
             f"- Price: ${prices['prompt']:g} in and ${prices['completion']:g} out per million tokens, from "
             f"{data['prices']['source']}",
             f"- Tokens: {total['prompt_tokens']:,} in, {total['completion_tokens']:,} out, of which "
             f"{total['reasoning_tokens']:,} were reasoning"]
    if live:
        lines += ["", "Shipped and rejected count only what the model wrote.", "", *_table(
            ["Scenario", "Incident", "Outcome", "Shipped", "Rejected", "Causes the model claimed", "Model time", "Cost",
             "Registered checks"],
            [[f"{row['id']} {_plain(row['name'])}", row["incident"], row["outcome"], row["shipped"], row["rejected"],
              _causes(row), f"{_seconds(row):.1f} s", f"${row['cost_usd']:.4f}",
              "passed" if row["passed"] else "failed: " + ", ".join(name for name, ok in row["checks"].items() if not ok)]
             for row in live])]
        lines += ["", "## Every claim the verifier rejected", ""]
        for row in live:
            if not row["claims_rejected"]:
                lines += [f"**{row['id']}:** none.", ""]
                continue
            lines += [f"**{row['id']}:**", ""]
            for claim in row["claims_rejected"]:
                lines += [f"- {claim['claim_id']} ({_plain(claim['kind'])}): “{_plain(claim['text'])}”",
                          f"  - `{claim['reason_code']}`: {_plain(claim['reason'])}"
                          + (" **The facts were right. Only the citation was wrong.**" if claim["facts_right"] else ""),
                          *_note(claim["would_ship_if"])]
            lines.append("")
    if missing := [row for row in rows if not row["live"]]:
        lines += ["", "## No usable answer from the model", "",
                  "The stub finished these runs, so their claims are left out.", "",
                  *(f"- {row['id']}: {_plain(row['problem'])} (${row['cost_usd']:.4f})" for row in missing)]
    if retried := [row for row in rows if row["earlier_attempts"]]:
        lines += ["", "## Earlier attempts", "",
                  *(f"- {row['id']}: {_plain(attempt['problem'])} (${attempt['cost_usd']:.4f})"
                    for row in retried for attempt in row["earlier_attempts"])]
    return "\n".join(lines).rstrip() + "\n"


def comparison_page(data: dict, results: list[dict]) -> str:
    models = data["models"]
    asked = [model for model in models if model["answered"]]
    lines = ["# Live models on suite v3", "",
             "Each model drafts the claims for the same made-up incidents. The same deterministic verifier decides which "
             "claims ship.", "",
             f"One budget for all models: ${data['budget_usd']:.2f}. Counted: **${data['counted_usd']:.4f}** in "
             f"{_count(data['calls'], 'call')}.", "",
             *_table(["Model", "Status", "Answered", "Passed", "Shipped", "Rejected", "Cause found", "Unsupported causes claimed",
                      "Cost", "Median run", "Slowest run"],
                     [[model["model"], model["status"], f"{model['answered']}/{model['scenarios']}",
                       *([f"{model['passed']}/{model['answered']}", model["claims_shipped"], model["claims_rejected"],
                          f"{model['causes_found']}/{model['causes_provable']}", model["unsupported_causes_claimed"]]
                         if model["answered"] else ["–"] * 5),
                       f"${model['cost_usd']:.4f}",
                       *([f"{model['median_seconds']} s", f"{model['slowest_seconds']} s"] if model["answered"] else ["–"] * 2)]
                      for model in models])]
    other = data["counted_usd"] - sum(model["cost_usd"] for model in models)
    if other >= 0.00005:
        lines += ["", f"${other:.4f} of the total is not in the table. It went to calls that were interrupted, or to results "
                      "that were later replaced."]
    if notes := [model for model in models if model["note"]]:
        lines += ["", *(f"- **{model['model']}:** {_plain(model['note'])}" for model in notes)]
    if asked:
        reasons = sorted({reason for model in asked for reason in model["rejection_reasons"]})
        lines += ["", "## Why claims were rejected", ""]
        if reasons:
            lines += _table(["Reason", *(model["model"] for model in asked)],
                            [[f"`{reason}`", *(model["rejection_reasons"].get(reason, 0) for model in asked)] for reason in reasons]
                            + [["Right facts, wrong citation (counted above)",
                                *(model["rejected_with_right_facts"] for model in asked)]])
        else:
            lines.append("No claim was rejected.")
        links = ", ".join(f"[{result['model']}]({file_stem(result['model'])}.md)" for result in results if result["totals"]["answered"])
        lines += ["", f"Every rejected claim, with its reason and what would make it ship: {links}."]
        added = [f"{model['added_false_claims_rejected']} of {model['added_false_claims']} for {model['model']}" for model in asked]
        lines += ["", "The harness also adds the registered false claims to every run. They are not in the counts above. "
                      f"Rejected: {', '.join(added)}."]
        different = {frozenset(model["scenarios_answered"]) for model in asked}
        slow = ", ".join(f"{model['calls_over_app_limit']} of {model['calls']} for {model['model']}" for model in asked)
        lines += ["", "## How to read this", "",
                  "- There is one run per scenario. A difference of a few claims or one scenario can be chance.",
                  *(["- The models did not all answer the same scenarios, so their totals are not directly comparable."]
                    if len(different) > 1 else []),
                  "- **Passed** means the expectations registered for the scenario held. **Cause found** counts the scenarios "
                  "where the evidence can support a cause and the model claimed it in a form that shipped. **Unsupported "
                  "causes claimed** were rejected. Such a cause can still be the true one, when the run's window hides the proof.",
                  "- A shipped claim matches the evidence. It can still leave out something a responder would want.",
                  "- The incidents are made up, and the same author wrote them and the verifier's rules.",
                  "- Cost is what OpenRouter reported. A call whose cost is not known counts at its worst case.",
                  f"- Times are for the model calls only, from the machine that ran this. The app allows "
                  f"{LLMClient.timeout:g} seconds a call. Calls over that: {slow}. In the app, those runs would have been finished "
                  "by the stub."]
    return "\n".join(lines).rstrip() + "\n"


def file_stem(model_id: str) -> str:
    return re.sub(r"[^a-z0-9.]+", "-", model_id.lower())
