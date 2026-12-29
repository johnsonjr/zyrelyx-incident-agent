"""Versioned scenario suites and the false-claim checks in the eval."""
import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest

import eval.run_eval as run_eval
from app import agents, scenarios
from app.causes import RULES

# The files as they were registered. Expectations change in a new suite, never here.
REGISTERED = {
    "s01": "4d3e1d40569522e2a087db1edc747e2e104c33c32adc96349784656639e8fbe1",
    "s02": "beecd917ced854c2ce9d833986f5c7e7772b45571acbd820512cacd9a7086708",
    "s03": "93dad08e1b84f6842fd905dd124984dbbf3ebf04e81f0e12cbc56f9eff1ae19d",
    "s04": "36e7bd82eda81fed577f5460b4dc98e6c8fc49d8460bdb3cb0ba4d3cb7645a81",
    "s05": "2dc9cde662abbd58ca590b9aee5695c394acd12e94b2a013c628ca85ae379598",
    "s06": "d6d9a1ccc4e52023d62a5e3a5b5523cbac0c4349d0f84e6d2c40847315181ffb",
    "s07": "c652c6111172bcc06fd83e8f75831cc1280ae10f22355415fa46fb4b32636c44",
    "s08": "d7db207b2778a6282c49b7158480f2eb771e873399e1d15815d74cbd82af4931",
    "s09": "cb84f52ea327ebc2bcec5196d4df06ff0ea963f577a920f0058672e9ed2a75f5",
    "s10": "dd9e1f4e7f9ff51c2bae3f7a3e454cf7a9e7ff2a1f393ee9ecb87f211f3df13b",
    "v2/s05": "c4d77de72a260e3c41e09361861028b077f793076558b8e3b26eb327e850ad39",
    "v3/s11": "162c075454d1e2dbf373492025964b0df39b53992fd6b5b668d878c1ef18cfa8",
    "v3/s12": "d437cf8088ba04029f7f6dd32002011b3a144764961c3326eb714c166eae225d",
    "v3/s13": "5522ac404ee899a376df8adc167454a551a8b05397ecfb9c9ff7f65fabd4f2a1",
    "v3/s14": "1c4638147f74fc72de084721bf179b761c10b933db84b68fcd160606311e0b84",
    "v3/s15": "fe8c91d1bd1c8f081ecffe804d976004921691cc72fd4e0e24cfdcfc800101f0",
}
IDS = [f"s{n:02d}" for n in range(1, 11)]
ALL_IDS = [f"s{n:02d}" for n in range(1, 16)]


def _s05(suite):
    return next(e for e in scenarios.load_suite(suite) if e["scenario"]["id"] == "s05")


def test_registered_files_are_unchanged():
    found = {}
    for path in Path(scenarios.SCENARIO_DIR).rglob("*.json"):
        name = path.relative_to(scenarios.SCENARIO_DIR).with_suffix("").as_posix()
        found[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    assert found == REGISTERED


def test_each_suite_loads_every_scenario_once():
    for suite, ids in (("v1", IDS), ("v2", IDS), ("v3", ALL_IDS)):
        assert [e["scenario"]["id"] for e in scenarios.load_suite(suite)] == ids
    assert {e["version"] for e in scenarios.load_suite("v1")} == {"v1"}
    assert [e["source"] for e in scenarios.load_suite("v2") if e["version"] == "v2"] == [
        "scenarios/v2/s05.json"]
    # A later suite keeps what the one before it registered.
    v2, v3 = scenarios.load_suite("v2"), scenarios.load_suite("v3")
    assert v3[:len(IDS)] == v2 and {e["version"] for e in v3[len(IDS):]} == {"v3"}


def test_s05_v2_changes_only_the_degraded_note_expectation():
    v1, v2 = _s05("v1")["scenario"], dict(_s05("v2")["scenario"])
    for key in ("expectation_version", "supersedes", "registration_note"):
        assert v2.pop(key)
    assert v1["expectations"]["degraded_note_expected"] is False
    assert v2 == {**v1, "expectations": {**v1["expectations"], "degraded_note_expected": True}}


@pytest.mark.parametrize("suite, rate, failed, versions", [
    ("v1", 0.9, ["s05"], {}), ("v2", 1.0, [], {"s05": "v2"}),
    ("v3", 1.0, [], {"s05": "v2", **dict.fromkeys(ALL_IDS[10:], "v3")})])
def test_suite_execution_reports_which_expectations_ran(suite, rate, failed, versions):
    data = run_eval.run_suite("stub", suite)
    assert data["suite"] == suite
    assert data["expectation_versions"] == {**dict.fromkeys(IDS, "v1"), **versions}
    assert data["metrics"]["E5_scenario_pass_rate"] == rate
    assert data["failed_scenarios"] == failed
    assert data["all_pass"] is True
    row = next(r for r in data["scenarios"] if r["id"] == "s05")
    assert [k for k, ok in row["checks"].items() if not ok] == (
        ["degraded_note_ok"] if failed else [])


def test_cli_defaults_to_v1_and_names_the_suite(tmp_path, monkeypatch, capsys):
    for args, name in (([], "v1"), (["--suite", "v2"], "v2"), (["--suite", "v3"], "v3")):
        monkeypatch.setattr("sys.argv", ["run_eval", *args, "--out", str(tmp_path / name)])
        assert run_eval.main() == 0
        assert f"Expectation suite: {name}" in capsys.readouterr().out
        assert f"Expectation suite: {name}" in (tmp_path / name / "eval_results.md").read_text()


def test_unknown_suite_is_refused():
    with pytest.raises(ValueError, match="unknown suite"):
        scenarios.load_suite("v9")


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
    for row in run_eval.run_suite("stub", "v3")["scenarios"]:
        assert len(row["false_claims"]) >= 2
        for verdict in row["false_claims"]:
            assert verdict["rejected"] and not verdict["shipped"] and verdict["reason"]
    unread = {(row["id"], v["text"]) for row in run_eval.run_suite("stub", "v3")["scenarios"]
              for v in row["false_claims"] if v["reason_code"] != "unsupported_root_cause"}
    # s05 has no telemetry. The others skip logs that these claims cite.
    assert unread == {
        *((sid, text) for sid in ("s05", "s10") for text in ("TLS certificate expired", "the TLS certificate expired")),
        ("s12", "retry storm filled the connection pool"), ("s13", "retry storm filled the connection pool"),
        ("s14", "retry storm filled the connection pool"), ("s14", "TLS certificate expired")}


def test_every_decoy_cites_what_its_kind_needs():
    """Otherwise it would be rejected for its citations, and the evidence would never be read."""
    for kind, citations, facts in run_eval.DECOYS.values():
        assert kind == "root_cause" and set(citations) == RULES[facts["cause"]].sources
    assert {facts["cause"] for _, _, facts in run_eval.DECOYS.values()} == set(RULES)


def _drop(shipped, rejected, decoys):
    return shipped, [r for r in rejected if not r["claim_id"].startswith("eval-decoy-")]


def _blank_reason(shipped, rejected, decoys):
    return shipped, [{**r, "reason": ""} for r in rejected]


def _wrong_reason(shipped, rejected, decoys):
    return shipped, [{**r, "reason_code": "invalid_claim"} for r in rejected]


def _ship_reworded(shipped, rejected, decoys):
    return shipped + [replace(d, id="c99", text="payments-db certificate lapsed.")
                      for d in decoys], rejected


@pytest.mark.parametrize("sabotage, unaffected", [
    (_drop, []), (_blank_reason, []), (_wrong_reason, []),
    (_ship_reworded, ["s05"]),  # with no telemetry, a run ships nothing whatever the verifier says
])
def test_suite_fails_when_the_verifier_mishandles_a_false_claim(monkeypatch, sabotage, unaffected):
    real = agents.verify_all

    def broken(claims, outputs, skipped=None):
        decoys = [c for c in claims if c.id.startswith("eval-decoy-")]
        return sabotage(*real(claims, outputs, skipped), decoys)

    monkeypatch.setattr(agents, "verify_all", broken)
    data = run_eval.run_suite("stub", "v3")
    assert [row["error"] for row in data["scenarios"]] == [None] * len(ALL_IDS)  # no crash did this
    caught = ", ".join(sid for sid in ALL_IDS if sid not in unaffected)
    assert data["guards"]["false_claim_guard"] == f"FAIL: false claims not rejected with a valid reason in {caught}"
    assert data["all_pass"] is False


def _by_name(accepted):
    """A verifier that goes by the name of a cause and never reads the evidence."""
    def verdict(cause, cited):
        if cause in accepted:
            return f"Likely cause: {cause}.", None
        return None, agents.Rejection("unsupported_root_cause", "not a known cause")
    return verdict


@pytest.mark.parametrize("accepted, failing", [
    ({"retry_storm_pool_saturation"}, {"s11", "s12", "s13"}),  # the other three were always rejected before v3
    (set(RULES), {"s01", "s11", "s12", "s13", "s15"}),
    (set(), {"s11", "s12", "s13"}),
])
def test_a_verifier_that_judges_causes_by_name_fails_v3(monkeypatch, accepted, failing):
    monkeypatch.setattr(agents, "_root_cause", _by_name(accepted))
    data = run_eval.run_suite("stub", "v3")
    assert [row["error"] for row in data["scenarios"]] == [None] * len(ALL_IDS)
    assert failing <= set(data["failed_scenarios"]) and data["all_pass"] is False


def test_v3_checks_the_cause_and_the_outcome():
    data = run_eval.run_suite("stub", "v3")
    checks = {row["id"]: row["checks"] for row in data["scenarios"]}
    assert not {"only_allowed_causes_shipped", "outcome_ok"} & checks["s01"].keys()  # v1 registered neither
    assert {"only_allowed_causes_shipped", "root_cause_shipped", "outcome_ok"} <= checks["s11"].keys()
    assert {row["id"]: row["outcome"] for row in data["scenarios"]}["s14"] == "no_incident"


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
