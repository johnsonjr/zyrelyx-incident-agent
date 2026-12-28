"""Evaluators must pass today, and must exit nonzero when something breaks."""
import json
import os
import subprocess
import sys

import pytest

from app import verifier
from app.scenarios import load_scenarios
from eval import breaker, run_eval


def run_main(module, monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "argv", ["prog", "--out", str(tmp_path)])
    return module.main()


def test_stub_suite_passes_every_scenario(monkeypatch, tmp_path):
    assert run_main(run_eval, monkeypatch, tmp_path) == 0
    data = json.loads((tmp_path / "eval_results.json").read_text())
    assert [s["id"] for s in data["scenarios"] if s["passed"]] == [
        f"s{n:02d}" for n in range(1, 11)]
    assert data["decoys_drafted"] == data["decoys_rejected"] == 27
    assert "not live-LLM results" in (tmp_path / "eval_results.md").read_text()


def test_breaker_passes(monkeypatch, tmp_path):
    assert run_main(breaker, monkeypatch, tmp_path) == 0
    data = json.loads((tmp_path / "breaker_results.json").read_text())
    assert data["E4_claim_injection"]["caught"] == 10
    assert data["E7_mutation"]["rejected"] == data["E7_mutation"]["mutants"] > 200


@pytest.mark.parametrize("script", ["run_eval.py", "breaker.py"])
def test_evaluators_also_run_as_files(script, tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    path = os.path.join(os.path.dirname(run_eval.__file__), script)
    done = subprocess.run([sys.executable, path, "--out", str(tmp_path)], cwd=tmp_path,
                          env=env, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr


def test_one_failing_stub_scenario_fails_the_suite(monkeypatch, tmp_path):
    scenarios = load_scenarios()
    scenarios[4]["expectations"]["degraded_note_expected"] = False  # s05, revision 1
    monkeypatch.setattr(run_eval, "load_scenarios", lambda: scenarios)
    assert run_main(run_eval, monkeypatch, tmp_path) == 1


@pytest.mark.parametrize("module", [run_eval, breaker])
def test_a_verifier_that_accepts_the_decoy_fails_both(module, monkeypatch, tmp_path):
    monkeypatch.setattr(verifier, "_verify_tls_expiry",
                        lambda cited: verifier.Verdict("supported", text="TLS expired."))
    assert run_main(module, monkeypatch, tmp_path) == 1


def test_a_verifier_that_always_rejects_tls_fails_the_control(monkeypatch, tmp_path):
    monkeypatch.setattr(verifier, "_verify_tls_expiry",
                        lambda cited: verifier.Verdict("unsupported_root_cause", reason="no"))
    assert run_main(breaker, monkeypatch, tmp_path) == 1


def test_s05_registration_records_its_revision():
    s05 = next(s for s in load_scenarios() if s["id"] == "s05")
    assert s05["registration"]["revision"] == 2
    assert s05["expectations"]["degraded_note_expected"] is True
    others = [s for s in load_scenarios() if s["id"] != "s05"]
    assert len(others) == 9 and not any("registration" in s for s in others)
