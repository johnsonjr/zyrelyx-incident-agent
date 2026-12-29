"""Live evaluation of suite v3: several OpenRouter models in turn, one budget.

    python -m eval.live_run            estimate only: sends nothing, needs no key
    python -m eval.live_run --run      spends money, with the key in OPENROUTER_API_KEY
    python -m eval.live_run --check    checks saved results again, offline

The budget covers everything recorded in the output folder. Running again goes on
from there: it keeps the answers it already has from the same code, asks only for
the missing ones, and counts what earlier runs spent.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import math
import os
import subprocess
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from app import agents
from app.causes import RULES
from app.llm import LLMClient, StubLLM
from app.pipeline import run_incident
from app.scenarios import alert_for, incident_for, load_suite
from app.telemetry import collect_all
from eval import live_report
from eval.run_eval import RunStopped, drafted_rejections, run_scenario
from eval.spend import (BASELINE, DEFAULT_MODELS, PINNED, PINNED_ON, Ledger, MeteredOpenRouter, Model, ModelStopped,
                        on_known_endpoints, per_million, price_list, step)

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "evidence" / "v2" / "live"
SUITE = "v3"
# One of each kind of evidence. The other scenarios send a model the prompt of s01
# again or only reword its alert, and s05 never calls a model.
SCENARIOS = ("s01", "s10", "s11", "s12", "s13", "s14", "s15")
# The code a result depends on. Pages and the server are not part of it.
CODE = tuple(f"app/{name}.py" for name in (
    "agents", "causes", "counterfactual", "incidents", "llm", "pipeline", "routing", "scenarios", "stub",
    "telemetry")) + ("eval/live_run.py", "eval/run_eval.py", "eval/spend.py")
CALL_SECONDS, RUN_SECONDS = 60.0, 120.0
MISSES_IN_A_ROW = 2

# For the estimate only. v1's live prompts came to 2.2 bytes a token on Claude Haiku
# 4.5, and newer tokenizers split numbers more finely. v1's drafts took about 1,100
# output tokens. How much a model reasons at low effort is an assumption.
BYTES_PER_TOKEN = 1.7
ANSWER_TOKENS = {"triage": 120, "draft": 1080}
REASONING_TOKENS = {"triage": 100, "draft": 720}


# ---------------------------------------------------------------- estimate

class _Sizer(StubLLM):
    """Answers as the stub does and notes the size of each request."""

    def __init__(self):
        self.requests: list[tuple[str, int, int]] = []

    def complete_json(self, system: str, user: str, max_tokens: int = 1500):
        self.requests.append((step(system), len((system + user).encode()), max_tokens))
        return super().complete_json(system, user, max_tokens)


def requests_for(entry: dict) -> list[tuple[str, int, int]]:
    """The calls a scenario makes: step, prompt bytes and output limit."""
    alert, inject, failure_point = alert_for(entry["scenario"])
    sizer = _Sizer()
    run_incident(alert, client=sizer, inject=inject, failure_point=failure_point,
                 incident=incident_for(entry["scenario"]))
    return sizer.requests


def estimate(model: Model, requests: list[tuple[str, int, int]]) -> float:
    return sum(model.cost(size / BYTES_PER_TOKEN,
                          ANSWER_TOKENS[name] + (REASONING_TOKENS[name] if model.effort else 0))
               for name, size, _ in requests)


def at_the_limits(model: Model, requests: list[tuple[str, int, int]]) -> float:
    """The same prompts, with every reply as long as it is allowed to be."""
    return sum(model.cost(size / BYTES_PER_TOKEN, limit) for _, size, limit in requests)


# ---------------------------------------------------------------- one model

def _provable_causes(incident: str, window) -> list[str]:
    evidence = collect_all(incident, window)
    return [cause for cause, rule in RULES.items() if agents.verify_claim(
        agents.Claim("", "-", "root_cause", sorted(rule.sources), {"cause": cause}), evidence) is None]


def _same_rejection(record: dict, evidence: dict) -> bool:
    """Whether the verifier still rejects a saved claim for the same reason."""
    claim = agents.Claim(record["claim_id"], *(record[key] for key in ("text", "kind", "citations", "facts")))
    _, rejected = agents.verify_all([claim], evidence)
    return bool(rejected) and rejected[0]["reason_code"] == record["reason_code"]


def _rejection(record: dict, evidence: dict) -> dict:
    note = record["counterfactual"]
    corrected = note.get("corrected_claim") or {}
    return {**{key: record[key] for key in ("claim_id", "kind", "text", "citations", "facts", "reason_code", "reason")},
            "would_ship_if": note["condition"],
            # The verifier accepted the same facts once they had the right citations.
            "facts_right": corrected.get("kind") == record["kind"] and corrected.get("facts") == record["facts"],
            # Malformed fields are saved shortened or left out, and then the reason can't be checked again.
            "can_be_rechecked": _same_rejection(record, evidence)}


def _ask(entry: dict, client: LLMClient) -> dict:
    """One scenario. If the model gave no usable answer the stub finished the run, so
    its claims are left out: nothing here may pass for the model's work."""
    row, report = run_scenario(entry, client, deadline_seconds=RUN_SECONDS)
    if report is None or report["provider"] != client.name:
        notes = report["degraded_notes"] if report else []
        problem = next((note for note in notes if note.startswith("LLM provider")), row["error"])
        return {"live": False, "problem": problem}
    causes = {verdict: [c["facts"].get("cause") for c in claims if c["kind"] == "root_cause" and isinstance(c["facts"], dict)]
              for verdict, claims in (("shipped", report["claims_shipped"]), ("rejected", drafted_rejections(report)))}
    return {"live": True, **{key: row[key] for key in (
                "expectations", "outcome", "passed", "checks", "shipped", "rejected", "false_claims", "tools", "wall_seconds")},
            "causes": {"provable": _provable_causes(row["incident"], report["alert"].get("window")), **causes},
            "evidence": sorted(report["tool_outputs"]),
            "claims_shipped": report["claims_shipped"],
            "claims_rejected": [_rejection(record, report["tool_outputs"]) for record in drafted_rejections(report)]}


_NO_REPLY_YET = "no reply yet, counted at its worst case"


def _calls(ledger: Ledger, after: int) -> list[dict]:
    return [{"call": call["call"], "step": call["step"], "seconds": call.get("seconds"), "cost_usd": call["counted_usd"],
             "basis": call.get("basis", _NO_REPLY_YET),
             **{key: call[key] for key in ("provider", "prompt_tokens", "completion_tokens", "reasoning_tokens", "problem")
                if call.get(key) is not None}} for call in ledger.since(after)]


def ask_model(model: Model, entries: list[dict], ledger: Ledger, data: dict, save) -> str | None:
    """Ask for every scenario that has no answer yet, saving after each one.
    Returns why it stopped early, if it did."""
    client = MeteredOpenRouter(model, ledger, CALL_SECONDS)
    misses = 0
    for entry in entries:
        scenario = entry["scenario"]
        earlier = data["scenarios"].get(scenario["id"])
        if earlier and earlier["live"]:
            continue
        client.scenario, before, stopped = scenario["id"], ledger.last, None
        try:
            answer = _ask(entry, client)
        except RunStopped as stop:
            answer, stopped = {"live": False, "problem": str(stop)}, str(stop)
        ledger.wait(CALL_SECONDS)
        calls = _calls(ledger, before)
        answer["problem"] = next((call["problem"] for call in reversed(calls) if "problem" in call),
                                 answer.get("problem")) if not answer["live"] else None
        row = {"id": scenario["id"], "name": scenario["name"], "incident": incident_for(scenario), **answer,
               "calls": calls, "cost_usd": sum(call["cost_usd"] for call in calls),
               "earlier_attempts": [*earlier["earlier_attempts"],
                                    {"problem": earlier["problem"], "cost_usd": earlier["cost_usd"]}] if earlier else []}
        data["scenarios"][scenario["id"]] = row
        save()
        print(f"  {row['id']}  " + (f"shipped {row['shipped']}, rejected {row['rejected']}, "
                                    f"{'passed' if row['passed'] else 'FAILED ITS CHECKS'}" if row["live"]
                                    else f"no answer: {row['problem']}")
              + f"  ${row['cost_usd']:.4f}  {sum(call['seconds'] or 0 for call in calls):.1f} s", flush=True)
        if stopped:
            return stopped
        misses = 0 if row["live"] else misses + 1
        if misses == MISSES_IN_A_ROW:
            return f"{MISSES_IN_A_ROW} scenarios in a row got no usable answer, so the rest were not tried"
    return None


# ---------------------------------------------------------------- results

def totals(rows: list[dict], selected: int) -> dict:
    live = [row for row in rows if row["live"]]
    calls = [call for row in live for call in row["calls"]]
    rejected = [claim for row in live for claim in row["claims_rejected"]]
    seconds = sorted(sum(call["seconds"] for call in row["calls"]) for row in live)
    decoys = [verdict for row in live for verdict in row["false_claims"]]
    provable = [row["causes"] for row in live if row["causes"]["provable"]]
    claimed = [(cause, row["causes"]["provable"]) for row in live
               for cause in row["causes"]["shipped"] + row["causes"]["rejected"]]
    return {
        "scenarios": selected, "answered": len(live), "passed": sum(row["passed"] for row in live),
        "claims_shipped": sum(row["shipped"] for row in live), "claims_rejected": len(rejected),
        "rejected_with_right_facts": sum(claim["facts_right"] for claim in rejected),
        "rejection_reasons": dict(Counter(claim["reason_code"] for claim in rejected).most_common()),
        "causes_found": sum(bool(set(cause["shipped"]) & set(cause["provable"])) for cause in provable),
        "causes_provable": len(provable),
        "unsupported_causes_claimed": sum(cause not in right for cause, right in claimed),
        "added_false_claims_rejected": sum(verdict["rejected"] and not verdict["shipped"] for verdict in decoys),
        "added_false_claims": len(decoys),
        "cost_usd": round(sum(row["cost_usd"] + sum(a["cost_usd"] for a in row["earlier_attempts"]) for row in rows), 6),
        **{key: sum(call.get(key, 0) for call in calls)
           for key in ("prompt_tokens", "completion_tokens", "reasoning_tokens")},
        "median_seconds": round(seconds[(len(seconds) - 1) // 2], 1) if seconds else None,
        "slowest_seconds": round(seconds[-1], 1) if seconds else None,
        "calls": len(calls), "calls_over_app_limit": sum(call["seconds"] > LLMClient.timeout for call in calls),
    }


def verifier_failures(row: dict) -> list[str]:
    """Checks that only a broken verifier can fail, whatever the model wrote."""
    return [check for check in ("false_claims_not_shipped", "false_claims_rejected_with_reason", "citation_support_ok")
            if row["live"] and not row["checks"][check]]


def _write(path: Path, text: str) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8", newline="\n")
    os.replace(temporary, path)


def fingerprint() -> str:
    """Identifies the code and scenarios behind a result."""
    files = sorted([*(ROOT / name for name in CODE), *(ROOT / "scenarios").rglob("*.json")])
    digest = hashlib.sha256()
    for path in files:
        digest.update(path.relative_to(ROOT).as_posix().encode() + b"\0")
        digest.update(path.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return digest.hexdigest()[:16]


def _commit() -> str:
    def git(*args) -> str:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    try:
        changed = git("status", "--porcelain", "--", "app", "eval", "scenarios")
        return git("rev-parse", "HEAD") + (" with uncommitted changes" if changed else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _open_results(out: Path, model: Model, prices: str) -> dict:
    """This model's results so far, or a new record if there are none from this code.
    Results from other code are set aside, not deleted."""
    path = out / f"{live_report.file_stem(model.id)}.json"
    code = fingerprint()
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["code"] == code:
            return {**data, "scenarios": {row["id"]: row for row in data["scenarios"]}}
        aside = out / "other_code"
        aside.mkdir(exist_ok=True)
        os.replace(path, aside / f"{path.stem}-{data['code']}.json")
    return {"model": model.id, "status": None, "note": None, "suite": SUITE, "started": _now(), "updated": None,
            "commit": _commit(), "code": code,
            "settings": {"reasoning_effort": model.effort or "none asked for",
                         "output_limits": {"triage": agents.TRIAGE_TOKENS, "draft": agents.DRAFT_TOKENS},
                         "call_seconds": CALL_SECONDS},
            "prices": {"source": prices, "usd_per_million": {"prompt": per_million(model.prompt),
                                                             "completion": per_million(model.completion)}},
            "scenarios": {}}


def _save(out: Path, data: dict, selected: list[str], note: str | None, skipped: bool = False) -> None:
    rows = [data["scenarios"][sid] for sid in sorted(data["scenarios"])]
    wanted = {*selected, *data["scenarios"]}
    answered = {row["id"] for row in rows if row["live"]}
    saved = {**data, "note": note, "updated": _now(), "totals": totals(rows, len(wanted)), "scenarios": rows,
             "status": ("complete" if answered == wanted else "incomplete" if answered
                        else "skipped" if skipped else "no answers")}
    path = out / f"{live_report.file_stem(data['model'])}.json"
    _write(path, json.dumps(saved, indent=2) + "\n")
    _write(path.with_suffix(".md"), live_report.model_page(saved))


def _results(out: Path) -> list[dict]:
    order = {name: place for place, name in enumerate((*DEFAULT_MODELS, BASELINE))}
    results = [json.loads(path.read_text(encoding="utf-8")) for path in out.glob("*.json") if path.stem != "comparison"]
    return sorted(results, key=lambda data: (order.get(data["model"], len(order)), data["model"]))


def _comparison(results: list[dict], ledger: Ledger) -> dict:
    return {"suite": SUITE, "budget_usd": ledger.budget, "counted_usd": round(ledger.spent, 6),
            "calls": ledger.last,
            "models": [{**{key: result[key] for key in ("model", "status", "note", "commit", "code", "settings", "prices")},
                        **result["totals"], "scenarios_answered": [row["id"] for row in result["scenarios"] if row["live"]]}
                       for result in results]}


def compare(out: Path, ledger: Ledger) -> dict:
    """The comparison, worked out from the result files in the folder."""
    results = _results(out)
    data = _comparison(results, ledger)
    _write(out / "comparison.json", json.dumps(data, indent=2) + "\n")
    _write(out / "comparison.md", live_report.comparison_page(data, results))
    return data


def _recheck(row: dict, scenario: dict) -> list[str]:
    """Put one run's claims through the verifier again, on evidence collected again."""
    captured = collect_all(incident_for(scenario), alert_for(scenario)[0].get("window"))
    evidence = {source: captured[source] for source in row["evidence"]}
    problems = []
    for saved in row["claims_shipped"]:
        shipped, _ = agents.verify_all([agents.Claim(**saved)], evidence)
        if not shipped or shipped[0].text != saved["text"]:
            problems.append(f"{saved['id']} was saved as shipped, and the verifier disagrees")
    for saved in row["claims_rejected"]:
        if saved["can_be_rechecked"] and not _same_rejection(saved, evidence):
            problems.append(f"{saved['claim_id']} was saved as rejected for {saved['reason_code']}, and the verifier disagrees")
    if (row["shipped"], row["rejected"]) != (len(row["claims_shipped"]), len(row["claims_rejected"])):
        problems.append("the claim counts do not match the claims")
    return problems


def check(out: Path) -> list[str]:
    """What is wrong with the saved results in a folder. Needs no key and no network."""
    saved = json.loads((out / "comparison.json").read_text(encoding="utf-8"))
    try:
        ledger = Ledger(out / "ledger.jsonl", saved["budget_usd"])
    except ValueError as error:
        return [str(error)]
    billed = {call["call"]: call for call in ledger.since(0)}
    suite = {entry["scenario"]["id"]: entry["scenario"] for entry in load_suite(SUITE)}
    problems = [] if ledger.spent <= ledger.budget else [f"${ledger.spent:.4f} was counted, over the ${ledger.budget:.2f} budget"]
    results = _results(out)
    for data in results:
        rows, name = data["scenarios"], data["model"]
        for row in rows:
            found = _recheck(row, suite[row["id"]]) if row["live"] else []
            for call in row["calls"]:
                entry = billed.get(call["call"], {"counted_usd": math.inf})
                same_cost = entry["counted_usd"] == call["cost_usd"] or (  # it can have ended for less since
                    call["basis"] == _NO_REPLY_YET and entry["counted_usd"] < call["cost_usd"])
                if (entry.get("model"), entry.get("scenario")) != (name, row["id"]) or not same_cost:
                    found.append(f"call {call['call']} does not match the ledger")
            if row["cost_usd"] != sum(call["cost_usd"] for call in row["calls"]):
                found.append("the cost is not the sum of its calls")
            problems += [f"{name} {row['id']}: {problem}" for problem in [*found, *verifier_failures(row)]]
        if data["totals"] != totals(rows, data["totals"]["scenarios"]):
            problems.append(f"{name}: the totals do not follow from the scenarios")
        page = out / f"{live_report.file_stem(name)}.md"
        if page.read_text(encoding="utf-8") != live_report.model_page(data):
            problems.append(f"{page.name} does not match its JSON file")
    if saved != _comparison(results, ledger):
        problems.append("comparison.json does not follow from the model files and the ledger")
    if (out / "comparison.md").read_text(encoding="utf-8") != live_report.comparison_page(saved, results):
        problems.append("comparison.md does not match comparison.json")
    return problems


# ---------------------------------------------------------------- command line

@contextlib.contextmanager
def _only_run(out: Path):
    """Two runs at once could each see room in the budget for the same dollar."""
    lock = out / ".running"
    try:
        os.close(os.open(lock, os.O_CREAT | os.O_EXCL))
    except FileExistsError:
        raise ValueError(f"another run is using {out}. If none is, delete {lock}") from None
    try:
        yield
    finally:
        lock.unlink(missing_ok=True)


def run(models: list[Model], entries: list[dict], requests: dict[str, list], ledger: Ledger, out: Path,
        prices: str) -> dict:
    selected = [entry["scenario"]["id"] for entry in entries]
    try:
        for model in models:
            data = _open_results(out, model, prices)
            missing = [sid for sid in selected if not data["scenarios"].get(sid, {}).get("live")]
            need = estimate(model, [request for sid in missing for request in requests[sid]])
            left = ledger.budget - ledger.spent
            print(f"\n{model.id}", flush=True)
            skipped = None
            if need > left:
                skipped = (f"about ${need:.2f} was needed for {len(missing)} scenarios and "
                           f"${left:.2f} of the ${ledger.budget:.2f} budget was left")
            elif missing:
                try:
                    model = on_known_endpoints(model)
                except ModelStopped as reason:
                    skipped = str(reason)
            if skipped:
                print(f"  Skipped: {skipped}.", flush=True)
                _save(out, data, selected, f"Skipped: {skipped}.", skipped=True)
                continue
            stopped = None
            if missing:
                stopped = ask_model(model, entries, ledger, data, lambda: _save(out, data, selected, "Interrupted."))
            _save(out, data, selected, f"Stopped early: {stopped}." if stopped else None)
    finally:
        comparison = compare(out, ledger)
    return comparison


def _arguments(argv):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--run", action="store_true", help="call the models and spend money; without it, only estimate")
    mode.add_argument("--check", action="store_true", help="put saved results through the verifier again; free and offline")
    parser.add_argument("--models", nargs="+", default=list(DEFAULT_MODELS), metavar="ID",
                        help=f"OpenRouter models, in run order (default: {' '.join(DEFAULT_MODELS)})")
    parser.add_argument("--baseline", action="store_true", help=f"also run {BASELINE}, the model v1 used, at the end")
    parser.add_argument("--budget", type=float, default=1.0, metavar="USD",
                        help="limit for everything recorded in the output folder, all models together (default: 1.00)")
    parser.add_argument("--scenarios", nargs="+", default=list(SCENARIOS), metavar="ID",
                        help=f"suite {SUITE} scenarios, or all (default: {' '.join(SCENARIOS)})")
    parser.add_argument("--out", type=Path, default=OUT, help="results folder (default: evidence/v2/live)")
    return parser, parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    parser, args = _arguments(argv)
    if args.check:
        if not (args.out / "comparison.json").exists():
            parser.error(f"there are no results in {args.out}")
        problems = check(args.out)
        malformed = sum(not claim["can_be_rechecked"] for result in _results(args.out) for row in result["scenarios"]
                        if row["live"] for claim in row["claims_rejected"])
        print("\n".join(problems) or "The saved results hold: every claim got the same verdict again, and every cost is in the ledger."
              + (f" Not checked: {malformed} malformed claims, which are saved in shortened form." if malformed else ""))
        return 1 if problems else 0
    suite = {entry["scenario"]["id"]: entry for entry in load_suite(SUITE)}
    requests = {sid: requests_for(entry) for sid, entry in suite.items()}
    calling = [sid for sid in suite if requests[sid]]
    chosen = calling if args.scenarios == ["all"] else sorted(set(args.scenarios))
    if unknown := [sid for sid in chosen if sid not in calling]:
        parser.error(f"no scenario that calls a model: {', '.join(unknown)}; choose from {', '.join(calling)}")
    entries = [suite[sid] for sid in chosen]

    listed = price_list()
    prices = "OpenRouter's live model list" if listed else f"fixed prices of {PINNED_ON}, because the live list could not be read"
    known = listed or PINNED
    names = list(dict.fromkeys([*args.models, *([BASELINE] if args.baseline else [])]))
    if unknown := [name for name in names if name not in known]:
        parser.error(f"no price for {', '.join(unknown)}, so its cost can't be limited")
    models = [known[name] for name in names]

    try:
        ledger = Ledger(args.out / "ledger.jsonl", args.budget)
    except ValueError as error:
        parser.error(str(error))
    calls = [request for sid in chosen for request in requests[sid]]
    print(f"Suite {SUITE}, {len(entries)} scenarios ({' '.join(chosen)}), {len(calls)} calls a model.\n"
          f"Prices in USD per million tokens, from {prices}.\n")
    for model in models:
        print(f"  {model.id:<32} {per_million(model.prompt):>5g} in {per_million(model.completion):>5g} out   "
              f"about ${estimate(model, calls):.2f}, or ${at_the_limits(model, calls):.2f} if every reply "
              f"used its whole output limit")
    print(f"\n  Estimate for all of it: ${sum(estimate(model, calls) for model in models):.2f}. "
          f"Budget: ${ledger.budget:.2f}, of which ${ledger.spent:.2f} is used.\n"
          "  Every call is checked against the budget at its worst case before it is sent.")
    if not args.run:
        print("\nThis was the estimate. No model was called. Add --run to start.")
        return 0
    if not os.environ.get("OPENROUTER_API_KEY", "").strip():
        parser.error("set OPENROUTER_API_KEY first")

    args.out.mkdir(parents=True, exist_ok=True)
    try:
        with _only_run(args.out):
            data = run(models, entries, requests, Ledger(ledger.path, args.budget), args.out, prices)
    except ValueError as error:
        parser.error(str(error))
    except KeyboardInterrupt:
        print(f"\nInterrupted. The answers so far are in {args.out}. Run the same command again to go on from there.")
        return 130
    asked = [model for model in data["models"] if model["model"] in names]
    broken = [f"{result['model']} {row['id']}: {', '.join(failed)}" for result in _results(args.out)
              for row in result["scenarios"] if (failed := verifier_failures(row))]
    print(f"\nCounted ${data['counted_usd']:.4f} of ${data['budget_usd']:.2f}. Results are in {args.out}")
    for model in asked:
        print(f"  {model['model']:<32} {model['status']}" + (f": {model['note']}" if model["note"] else ""))
    if broken:
        print("THE VERIFIER FAILED: " + "; ".join(broken))
    return 0 if not broken and all(model["status"] == "complete" for model in asked) else 1


if __name__ == "__main__":
    raise SystemExit(main())
