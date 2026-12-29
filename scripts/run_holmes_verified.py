#!/usr/bin/env python3
"""Put this app's verifier in front of HolmesGPT.

    python scripts/run_holmes_verified.py                   check the synthetic sample: free, no network
    python scripts/run_holmes_verified.py RECORDING.json    check a saved run again: free, no network
    python scripts/run_holmes_verified.py --live --dry-run  show the price and the limit, call no model
    python scripts/run_holmes_verified.py --live            run HolmesGPT: spends money, never above --max-cost-usd

A live run needs OPENROUTER_API_KEY and a virtualenv with requirements-holmes.txt.
Results go to evidence/holmes/. See docs/HOLMES.md.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.integrations.holmes import recording  # noqa: E402
from app.integrations.holmes.budget import BudgetError  # noqa: E402
from app.integrations.holmes.live import HolmesError, Investigation  # noqa: E402


class Redacted:
    """An output stream that hides the API key, whatever a library writes to it."""

    def __init__(self, stream, secret: str):
        self._stream, self._secret = stream, secret

    def write(self, text: str) -> int:
        return self._stream.write(text.replace(self._secret, "[redacted]") if self._secret else text)

    def __getattr__(self, name):
        return getattr(self._stream, name)


def options(arguments: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("recording", nargs="?", type=Path, default=recording.SAMPLE)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--model", default="openrouter/anthropic/claude-sonnet-5.6")
    parser.add_argument("--max-cost-usd", type=float, default=0.30)
    parser.add_argument("--max-steps", type=int, default=10)
    parser.add_argument("--max-output-tokens", type=int, default=6000)
    parser.add_argument("--out", type=Path, default=ROOT / "evidence" / "holmes")
    chosen = parser.parse_args(arguments)
    if chosen.live and chosen.recording != recording.SAMPLE:
        parser.error("--live makes a new recording, so it takes no file")
    if chosen.dry_run and not chosen.live:
        parser.error("--dry-run only applies to --live")
    if not 0 < chosen.max_cost_usd <= 1:
        parser.error("--max-cost-usd has to be above 0 and at most 1")
    if min(chosen.max_steps, chosen.max_output_tokens) < 1:
        parser.error("--max-steps and --max-output-tokens have to be at least 1")
    return chosen


def record(chosen: argparse.Namespace) -> Path | None:
    """Runs HolmesGPT and saves its answer before anything else can go wrong."""
    run = Investigation(chosen.model, chosen.max_cost_usd, chosen.max_steps, chosen.max_output_tokens)
    print(f"HolmesGPT {run.version}, {chosen.model}, at most {chosen.max_steps} steps\n"
          f"Limit: ${chosen.max_cost_usd:.2f}. The first model call costs at most "
          f"${run.budget.worst_case(run.first_request):.4f}.")
    if chosen.dry_run:
        print("Dry run: no model was called.")
        return None
    chosen.out.mkdir(parents=True, exist_ok=True)  # better to fail here than after paying
    result = run.run()
    when, model = result["run"]["recorded_at"].replace(":", "-"), chosen.model.rsplit("/", 1)[-1]
    path = chosen.out / f"{when}-{model}" / "recording.json"
    path.parent.mkdir()
    path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {path}")
    return path


def verify(path: Path, out: Path) -> None:
    verdicts = recording.check(recording.load(path))
    print(f"\n{verdicts['label']}\n{recording.describe_run(verdicts['run'])}\n")
    for claim in verdicts["shipped"]:
        print(f"SHIPPED   {claim['claim_id']}: {claim['text']}")
    for claim in verdicts["rejected"]:
        print(f"REJECTED  {claim['claim_id']}: {claim['text']}\n          {claim['reason_code']}: {claim['reason']}")
    folder = out / (path.parent.name if path.name == "recording.json" else path.stem)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "verdicts.json").write_text(json.dumps(verdicts, indent=2) + "\n", encoding="utf-8")
    (folder / "verdicts.md").write_text(recording.as_markdown(verdicts), encoding="utf-8")
    print(f"\n{len(verdicts['shipped'])} shipped, {len(verdicts['rejected'])} rejected. "
          f"Written to {folder}/verdicts.md and verdicts.json")


def main(arguments: list[str] | None = None) -> int:
    chosen = options(arguments)
    key = os.environ.get("OPENROUTER_API_KEY", "")
    with (contextlib.redirect_stdout(Redacted(sys.stdout, key)),
          contextlib.redirect_stderr(Redacted(sys.stderr, key))):
        try:
            path = record(chosen) if chosen.live else chosen.recording
            if path:
                verify(path, chosen.out)
        except (recording.RecordingError, BudgetError, HolmesError) as e:
            print(f"Stopped: {e}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
