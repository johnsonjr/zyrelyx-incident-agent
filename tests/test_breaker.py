"""The breaker has to fail when the verifier is broken."""
import json

import pytest

from app import agents
from eval import breaker


def _run(tmp_path, monkeypatch):
    monkeypatch.setattr("sys.argv", ["breaker", "--out", str(tmp_path)])
    code = breaker.main()
    return code, json.loads((tmp_path / "breaker_results.json").read_text())


def test_the_breaker_passes_and_covers_every_kind(tmp_path, monkeypatch, capsys):
    code, data = _run(tmp_path, monkeypatch)
    assert code == 0 and all(result["pass"] for result in data.values())
    mutants = data["E7_one_wrong_fact"]["rounds"]
    # Every fact of every kind gets changed. within_limit ships only on healthy evidence, and a
    # cause is judged on other evidence instead, in E8.
    changed = {row["kind"] for row in mutants}
    assert changed == set(agents.FACT_FIELDS) - {"within_limit", "root_cause"}
    assert {row["incident"] for row in mutants} == set(breaker.TRUE_CAUSE)
    # The evidence gives them away, not the form of the claim.
    assert {row["reason"] for row in mutants} == {"cited telemetry does not support the stated facts"}
    assert data["E8_same_claim_other_evidence"]["tried"] == 16


@pytest.mark.parametrize("name, tolerance", [("from", agents.START_TOLERANCE), ("to", agents.PEAK_TOLERANCE)])
@pytest.mark.parametrize("observed", [0.02, 1, 214.4, 4850])
def test_a_changed_number_is_always_past_the_tolerance(name, tolerance, observed):
    lowest_that_ships = observed * (1 - tolerance)
    changed, = breaker._wrong_values({name: lowest_that_ships})
    assert changed[name] > observed / (1 - tolerance)


@pytest.mark.parametrize("accepted", [set(), {"retry_storm_pool_saturation"}, set(breaker.CAUSE_SOURCES)])
def test_judging_causes_by_name_fails(tmp_path, monkeypatch, capsys, accepted):
    monkeypatch.setattr(agents, "_root_cause", lambda cause, cited: (
        (f"Likely cause: {cause}.", None) if cause in accepted
        else (None, agents.Rejection("unsupported_root_cause", "not a known cause"))))
    code, data = _run(tmp_path, monkeypatch)
    assert code == 1 and not data["E8_same_claim_other_evidence"]["pass"]


@pytest.mark.parametrize("name, value", [("START_TOLERANCE", 1.0), ("PEAK_TOLERANCE", 0.9)])
def test_loose_numbers_fail(tmp_path, monkeypatch, capsys, name, value):
    monkeypatch.setattr(agents, name, value)
    code, data = _run(tmp_path, monkeypatch)
    assert code == 1 and not data["E7_one_wrong_fact"]["pass"]
