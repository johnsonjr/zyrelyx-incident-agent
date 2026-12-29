"""Registered incident scenarios, shared by the eval harness and the workspace.

Suites select which registered expectations apply. v1 is the original
pre-registration in scenarios/. v2 is v1 with the files in scenarios/v2/
replacing the scenarios they name, so each scenario still runs once.
"""
from __future__ import annotations

import json
import os

SCENARIO_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scenarios")
SUITES = ("v1", "v2")


def _read_scenarios(directory: str, version: str) -> dict[str, dict]:
    found = {}
    for fname in sorted(f for f in os.listdir(directory) if f.endswith(".json")):
        path = os.path.join(directory, fname)
        with open(path) as f:
            scenario = json.load(f)
        source = os.path.relpath(path, os.path.dirname(SCENARIO_DIR)).replace(os.sep, "/")
        if scenario["id"] != fname.removesuffix(".json"):
            raise ValueError(f"{source}: id {scenario['id']!r} does not match the file name")
        if scenario.get("expectation_version", "v1") != version:
            raise ValueError(f"{source}: expected expectation_version {version!r}")
        found[scenario["id"]] = {"scenario": scenario, "version": version, "source": source}
    return found


def load_suite(suite: str) -> list[dict]:
    """Scenarios for a suite, one entry per id, each with the version and file
    its expectations came from."""
    if suite not in SUITES:
        raise ValueError(f"unknown suite {suite!r}; choose one of {', '.join(SUITES)}")
    entries = _read_scenarios(SCENARIO_DIR, "v1")
    if suite != "v1":
        for sid, entry in _read_scenarios(os.path.join(SCENARIO_DIR, suite), suite).items():
            if sid not in entries or entry["scenario"].get("supersedes") != entries[sid]["source"]:
                raise ValueError(f"{entry['source']}: must supersede the v1 file for {sid!r}")
            entries[sid] = entry
    if not entries:
        raise ValueError(f"no scenarios found in {SCENARIO_DIR}")
    return [entries[sid] for sid in sorted(entries)]


def alert_for(scn: dict) -> tuple[dict, bool, str | None]:
    """The alert, failure injection flag and failure point for a scenario."""
    inp = scn["input"]
    if inp.get("format") == "raw_log":
        alert = {"raw": inp.get("raw") or inp.get("raw_log") or inp.get("summary", ""),
                 "severity": inp.get("severity", "critical")}
    else:
        alert = {"service": inp.get("service", "payments-api"),
                 "severity": inp.get("severity", "critical"),
                 "signal": inp.get("summary", "")}
    if inp.get("window") == "first_10_minutes":
        alert["window"] = ["02:00", "02:10"]
    elif isinstance(inp.get("window"), list):
        alert["window"] = inp["window"]
    return alert, bool(scn.get("inject_failures")), inp.get("failure_point")
