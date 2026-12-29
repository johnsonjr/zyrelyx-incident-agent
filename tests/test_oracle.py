"""The answer-key check has to fail when the verifier is wrong, in either direction."""
import json
import random
from dataclasses import replace
from pathlib import Path

import pytest

from app import agents
from eval import oracle

ROOT = Path(__file__).parent.parent
REAL = agents.verify_all


def _accepts_everything(claims, outputs):
    return [replace(c, text="payments-api x: baseline average 1, incident peak 1.") for c in claims], []


def _rejects_everything(claims, outputs):
    return [], [{"claim_id": c.id} for c in claims]


def _prints_the_claimed_number(claims, outputs):
    shipped, rejected = REAL(claims, outputs)
    return [replace(c, text=f"baseline average 1, incident peak {c.facts['to']:.4g}.")
            if c.kind == "metric_change" else c for c in shipped], rejected


def _ignores_the_order_of_events(claims, outputs):
    shipped, rejected = REAL(claims, outputs)
    late = outputs["events:deploys"][1]["ts"] > "2026-12-03T02:10"
    return ([*shipped, *(c for c in claims if late and c.facts.get("cause") == oracle.CAUSE)], rejected)


def test_the_verifier_agrees_with_the_answer_key():
    data = oracle.run()
    assert data["passed"], data["examples"]
    assert all(group["claims"] > 100 for group in data["groups"].values())
    assert set(data["by_kind"]) == set(agents.FACT_FIELDS)
    assert all(row["true"] and row["false"] for row in data["by_kind"].values())


@pytest.mark.parametrize("broken, group", [
    (_accepts_everything, "false"), (_rejects_everything, "true"),
    (_prints_the_claimed_number, "near miss"), (_ignores_the_order_of_events, "false")])
def test_a_broken_verifier_fails(monkeypatch, broken, group):
    monkeypatch.setattr(oracle, "verify_all", broken)
    data = oracle.run(worlds=12)
    assert not data["passed"]
    assert group in {problem["group"] for problem in data["examples"]}


@pytest.mark.parametrize("kind", oracle.KINDS)
def test_each_world_is_what_its_name_says(kind):
    """The answer key labels the root cause by the name of the world, so the name must be right."""
    world = oracle.make_world(kind, random.Random(1))
    retries = max(p["value"] for p in oracle._points(world, "retry_attempts_per_min"))
    pool = max(p["value"] for p in oracle._points(world, "pool_active"))
    deployed = world["events:deploys"][1]["ts"][11:16]
    zero_backoff = "backoff_ms=0" in world["logs:checkout-api"][1]["msg"].split()
    broken = [name for name, is_broken in (
        ("no retry storm", retries < 100), ("pool never fills", pool < 40),
        ("deployed after the retries", deployed > "02:08"), ("backoff configured", not zero_backoff),
    ) if is_broken]
    assert broken == ([] if kind in ("as recorded", "rescaled") else [kind])


def test_the_published_report_is_what_the_code_produces():
    data = oracle.run()
    folder = ROOT / "evidence" / "v2"
    assert json.loads((folder / "oracle.json").read_text()) == data
    assert (folder / "oracle.md").read_text() == oracle.markdown(data)
    story = (ROOT / "DEVPOST_STORY.md").read_text()
    readme = (ROOT / "README.md").read_text()
    for text in (story, readme):
        assert f"{data['groups']['false']['claims']:,}" in text
        assert f"{data['groups']['true']['claims']:,}" in text
