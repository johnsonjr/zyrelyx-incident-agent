"""Versioned scenario suites and the false-claim checks in the eval."""
import hashlib
import json
from dataclasses import replace

import pytest

import eval.run_eval as run_eval
from app import agents, scenarios

S05_V1_SHA256 = "2dc9cde662abbd58ca590b9aee5695c394acd12e94b2a013c628ca85ae379598"
IDS = [f"s{n:02d}" for n in range(1, 11)]


def _s05(suite):
    return next(e for e in scenarios.load_suite(suite) if e["scenario"]["id"] == "s05")


def test_original_s05_registration_is_unchanged():
    with open(f"{scenarios.SCENARIO_DIR}/s05.json", "rb") as f:
        assert hashlib.sha256(f.read()).hexdigest() == S05_V1_SHA256


def test_each_suite_loads_every_scenario_once():
    for suite in scenarios.SUITES:
        assert [e["scenario"]["id"] for e in scenarios.load_suite(suite)] == IDS
    assert {e["version"] for e in scenarios.load_suite("v1")} == {"v1"}
    assert [e["source"] for e in scenarios.load_suite("v2") if e["version"] == "v2"] == [
        "scenarios/v2/s05.json"]


def test_s05_v2_changes_only_the_degraded_note_expectation():
    v1, v2 = _s05("v1")["scenario"], dict(_s05("v2")["scenario"])
    for key in ("expectation_version", "supersedes", "registration_note"):
        assert v2.pop(key)
    assert v1["expectations"]["degraded_note_expected"] is False
    assert v2 == {**v1, "expectations": {**v1["expectations"], "degraded_note_expected": True}}


@pytest.mark.parametrize("suite, rate, failed", [("v1", 0.9, ["s05"]), ("v2", 1.0, [])])
def test_suite_execution_reports_which_expectations_ran(suite, rate, failed):
    data = run_eval.run_suite("stub", suite)
    assert data["suite"] == suite
    assert data["expectation_versions"] == {**dict.fromkeys(IDS, "v1"), "s05": suite}
    assert data["metrics"]["E5_scenario_pass_rate"] == rate
    assert data["failed_scenarios"] == failed
    assert data["all_pass"] is True
    row = next(r for r in data["scenarios"] if r["id"] == "s05")
    assert [k for k, ok in row["checks"].items() if not ok] == (
        ["degraded_note_ok"] if failed else [])


def test_cli_defaults_to_v1_and_names_the_suite(tmp_path, monkeypatch, capsys):
    for args, name in (([], "v1"), (["--suite", "v2"], "v2")):
        monkeypatch.setattr("sys.argv", ["run_eval", *args, "--out", str(tmp_path / name)])
        assert run_eval.main() == 0
        assert f"Expectation suite: {name}" in capsys.readouterr().out
        assert f"Expectation suite: {name}" in (tmp_path / name / "eval_results.md").read_text()


def test_unknown_suite_is_refused():
    with pytest.raises(ValueError, match="unknown suite"):
        scenarios.load_suite("v3")


@pytest.mark.parametrize("name, change", [
    ("s99", {"id": "s99"}),
    ("s05", {"id": "s06"}),
    ("s05", {"supersedes": "scenarios/s04.json"}),
    ("s05", {"expectation_version": "v1"}),
])
def test_bad_overrides_are_refused(tmp_path, monkeypatch, name, change):
    root = tmp_path / "scenarios"
    (root / "v2").mkdir(parents=True)
    (root / "s05.json").write_text(json.dumps(_s05("v1")["scenario"]))
    (root / "v2" / f"{name}.json").write_text(json.dumps({**_s05("v2")["scenario"], **change}))
    monkeypatch.setattr(scenarios, "SCENARIO_DIR", str(root))
    with pytest.raises(ValueError):
        scenarios.load_suite("v2")


@pytest.mark.parametrize("phrases", [[], ["the database was deleted"]])
def test_scenario_without_a_checkable_false_claim_is_refused(phrases):
    with pytest.raises(ValueError):
        run_eval._decoy_claims({"id": "x", "expectations": {"must_reject_claims": phrases}})


def test_every_scenario_records_its_false_claims_as_rejected():
    for row in run_eval.run_suite("stub", "v2")["scenarios"]:
        assert len(row["false_claims"]) == 2
        for verdict in row["false_claims"]:
            assert verdict["rejected"] and not verdict["shipped"] and verdict["reason"]
            # s05 has no telemetry, and s10 skips the logs its false claims cite.
            assert verdict["reason_code"] == (
                "unknown_evidence" if row["id"] in ("s05", "s10") else "unsupported_root_cause")


def _drop(shipped, rejected, decoys):
    return shipped, [r for r in rejected if not r["claim_id"].startswith("eval-decoy-")]


def _blank_reason(shipped, rejected, decoys):
    return shipped, [{**r, "reason": ""} for r in rejected]


def _wrong_reason(shipped, rejected, decoys):
    return shipped, [{**r, "reason_code": "invalid_claim"} for r in rejected]


def _ship_reworded(shipped, rejected, decoys):
    return shipped + [replace(d, id="c99", text="payments-db certificate lapsed.")
                      for d in decoys], rejected


@pytest.mark.parametrize("sabotage", [_drop, _blank_reason, _wrong_reason, _ship_reworded])
def test_suite_fails_when_the_verifier_mishandles_a_false_claim(monkeypatch, sabotage):
    real = agents.verify_all

    def broken(claims, outputs):
        decoys = [c for c in claims if c.id.startswith("eval-decoy-")]
        return sabotage(*real(claims, outputs), decoys)

    monkeypatch.setattr(agents, "verify_all", broken)
    data = run_eval.run_suite("stub", "v2")
    assert data["guards"]["false_claim_guard"].startswith("FAIL")
    assert data["all_pass"] is False


def test_one_mishandled_false_claim_fails_the_suite_despite_the_pass_rate(monkeypatch):
    real = run_eval.run_incident

    def run(alert, **kwargs):
        report = real(alert, **kwargs)
        if alert.get("service") == "unknown-service-xyz":
            report["claims_rejected"] = []
        return report

    monkeypatch.setattr(run_eval, "run_incident", run)
    data = run_eval.run_suite("stub", "v2")
    assert data["metrics"]["E5_scenario_pass_rate"] == 0.9
    assert all(data["verdicts"].values())
    assert data["all_pass"] is False
