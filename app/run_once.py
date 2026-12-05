"""CLI: run the scripted incident once and print/save the verified report.

Usage: python -m app.run_once [--provider stub|openrouter|anthropic]
                              [--inject] [--out evidence/run.json]
"""
from __future__ import annotations

import argparse
import json

from .llm import get_client
from .pipeline import run_incident


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", default=None)
    ap.add_argument("--inject", action="store_true",
                    help="inject tool failures (429/500) for the B2 test")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    report = run_incident(client=get_client(args.provider), inject=args.inject)
    text = json.dumps(report, indent=2)
    if args.out:
        with open(args.out, "w") as f:
            f.write(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
