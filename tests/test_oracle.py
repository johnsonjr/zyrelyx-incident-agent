"""The answer-key check has to fail when the verifier is wrong, in either direction."""
import json
import random
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from app import agents, causes
from app.causes import RULES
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
    late = outputs["events:deploys"][-1]["ts"] > "2026-12-03T02:10"
    return ([*shipped, *(c for c in claims if late and c.facts.get("cause") == oracle.STORM)], rejected)


def _rejects_by_name(cause):
    def verify(claims, outputs):
        shipped, rejected = REAL(claims, outputs)
        return [c for c in shipped if c.facts.get("cause") != cause], rejected
    return verify


def _accepts_by_name(cause):
    def verify(claims, outputs):
        shipped, rejected = REAL(claims, outputs)
        return shipped or [c for c in claims if c.facts.get("cause") == cause], rejected
    return verify


def test_the_verifier_agrees_with_the_answer_key():
    data = oracle.run()
    assert data["passed"], data["examples"]
    assert all(group["claims"] > 100 for group in data["groups"].values())
    assert set(data["by_kind"]) == set(agents.FACT_FIELDS)
    assert set(data["by_cause"]) == set(RULES)
    assert all(row["true"] and row["false"] for rows in ("by_kind", "by_cause") for row in data[rows].values())


@pytest.mark.parametrize("broken, group", [
    (_accepts_everything, "false"), (_rejects_everything, "true"),
    (_prints_the_claimed_number, "near miss"), (_ignores_the_order_of_events, "false"),
    *((_rejects_by_name(cause), "true") for cause in oracle.CAUSES),
    *((_accepts_by_name(cause), "false") for cause in oracle.CAUSES)])
def test_a_broken_verifier_fails(monkeypatch, broken, group):
    monkeypatch.setattr(oracle, "verify_all", broken)
    data = oracle.run(worlds=30)
    assert not data["passed"]
    assert group in {problem["group"] for problem in data["examples"]}


@pytest.mark.parametrize("cause, check", [
    (cause, check) for cause, checks in {
        oracle.STORM: (0, 1, 2, 3), oracle.TLS: (0, 1),
        # The first check of these two is there to be read: the second one can't hold without it.
        oracle.CRASH: (1, 2), oracle.SURGE: (1, 2)}.items() for check in checks])
def test_every_check_of_every_rule_is_needed(monkeypatch, cause, check):
    """Switch off one check at a time: some near miss must then ship a false cause."""
    rule = RULES[cause]
    real = rule.checks

    def lenient(self):
        return [c._replace(ok=True) if i == check else c for i, c in enumerate(real(self))]

    monkeypatch.setattr(rule, "checks", lenient)
    monkeypatch.setattr(rule, "finding", lambda self: "Likely cause.")
    data = oracle.run()
    assert data["by_cause"][cause]["false wrong"] > 0
    assert data["by_cause"][cause]["true wrong"] == 0


def test_a_verifier_that_reads_past_missing_minutes_fails(monkeypatch):
    """With a day between readings, none is ever missing: three readings in a list are three minutes in a row."""
    monkeypatch.setattr(causes, "STEP", timedelta(days=1))
    data = oracle.run()
    assert {cause for cause, row in data["by_cause"].items() if row.get("false wrong")} == {
        oracle.STORM, oracle.CRASH, oracle.SURGE}
    assert all("lost" in problem["world"] or problem["world"].endswith(("in between", "in a row"))
               for problem in data["examples"])


def test_the_answer_key_has_to_see_each_cause_both_ways(monkeypatch):
    monkeypatch.setattr(oracle, "RECORDED", oracle.RECORDED[:1])
    data = oracle.run(worlds=1)
    assert data["problems"] == 0 and not data["passed"]


def _readings(world, metric):
    return {p["ts"][11:16]: p["value"] for p in oracle._points(world, metric)}


def _what_is_off(incident, world):
    """What a person would notice, read from the raw records of one world."""
    logs = world["logs:payments-api"]
    first_error = next(line for line in logs if line["level"] == "ERROR")["msg"]
    pool, waiting = _readings(world, "pool_active"), _readings(world, "pool_wait")
    requests, retries = _readings(world, "requests_per_min"), _readings(world, "retry_attempts_per_min")
    latency, errors = _readings(world, "p99_ms"), _readings(world, "error_rate_5xx_pct")
    silent = [m for m in pool if m not in {p["ts"][11:16] for p in world["metrics:pool"]["series"]["db_cpu_pct"]}]
    busy = [minute for minute, value in requests.items() if value > 1800]

    def apart(minutes):
        """At least three of them, with no two in a row."""
        times = [int(minute[3:]) for minute in minutes]
        return len(times) > 2 and all(later - earlier > 1 for earlier, later in zip(times, times[1:]))

    checks = {
        "INC-001": lambda: {
            "no retry storm": max(retries.values()) < 100, "pool never fills": max(pool.values()) < 40,
            "nothing was deployed": len(world["events:deploys"]) == 1,
            "deployed after the retries": world["events:deploys"][-1]["ts"][11:16] > "02:08",
            "backoff configured": "backoff_ms=0" not in world["logs:checkout-api"][1]["msg"].split(),
            "retry readings lost around the deploy": "02:07" not in retries,
            "pool readings lost as retries rose": not {"02:08", "02:09", "02:10"} & set(pool)},
        "INC-002": lambda: {
            "expired after the errors": not any(end in line["msg"] for line in logs for end in (
                "certificate for payments-db expired", "certificate for payments-db expires in 20 minutes")),
            "handshake failed for another reason": "TLS" in first_error and "expired" not in first_error,
            "something else failed first": "TLS" not in first_error},
        "INC-003": lambda: {
            "only the readings stopped": min(pool.values()) > 0, "only the connections dropped": not silent,
            "the pool was full first": pool.get("02:11") == 40 and waiting["02:11"] > 0,
            "one missed reading": len(silent) == 1, "the database answered in between": apart(silent),
            "pool readings lost right before it stopped": "02:11" not in pool or "02:11" not in waiting},
        "INC-004": lambda: {
            "requests rise after the errors": bool(busy) and min(busy) > "02:12",
            "busy readings never in a row": apart(busy),
            "latency or errors lost as requests rose": "02:08" not in latency or "02:08" not in errors,
            "the extra requests are retries": max(retries.values()) > 1000,
            "requests rise by a third": not busy and max(requests.values()) > 1400,
            "one busy minute": len(busy) == 1},
    }[incident]()
    return [name for name, off in checks.items() if off]


@pytest.mark.parametrize("seed", range(5))
@pytest.mark.parametrize("incident, kind", oracle.RECORDED + oracle.VARIED)
def test_each_world_is_what_its_name_says(incident, kind, seed):
    """The answer key says which cause is true from the name of the world, so the name must be right."""
    world, cause = oracle.make_world(incident, kind, random.Random(seed))
    established = kind not in oracle.INCIDENTS[incident][2]
    assert _what_is_off(incident, world) == ([] if established else [kind])
    assert cause == (oracle.INCIDENTS[incident][0] if established else None)
    if kind == "some readings lost":
        recorded = oracle.make_world(incident, "as recorded", random.Random(seed))[0]
        assert all(0 < len(_readings(world, metric)) < len(_readings(recorded, metric)) for metric in oracle.SOURCE)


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
