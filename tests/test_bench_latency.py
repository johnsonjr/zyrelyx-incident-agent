"""The latency benchmark must measure real, correct runs and fail on anything else."""
import json

import pytest

from app import pipeline
from eval import bench_latency as bench


@pytest.fixture(autouse=True)
def no_trace_database(monkeypatch):
    monkeypatch.setattr(bench.tracing.STORE, "database", None)


@pytest.fixture
def change_report(monkeypatch):
    """Make every run return a report changed by the given function."""
    real = pipeline.run_incident

    def install(change):
        def run(**kwargs):
            report = real(**kwargs)
            change(report)
            return report
        monkeypatch.setattr(pipeline, "run_incident", run)
    return install


def test_percentiles_are_measured_values():
    values = [float(v) for v in range(100, 0, -1)]
    assert [bench.percentile(values, p) for p in (0.5, 0.95, 1.0)] == [50, 95, 100]
    assert bench.percentile([7.0], 0.5) == bench.percentile([7.0], 0.95) == 7.0


def test_a_real_benchmark_passes_and_writes_both_files(tmp_path, capsys):
    assert bench.main(["--runs", "5", "--failure-runs", "2", "--out", str(tmp_path / "new")]) == 0
    data = json.loads((tmp_path / "new" / "bench_latency.json").read_text())
    normal, failed = data["groups"]["normal"], data["groups"]["tool_failure"]
    assert data["passed"] and (normal["measured"], failed["measured"]) == (5, 2)
    for group in (normal, failed):
        assert set(group["latency_ms"]) == {"total", *bench.STAGES, "counterfactual"}
        for stats in group["latency_ms"].values():
            assert 0 < stats["p50"] <= stats["p95"] <= stats["max"]
        assert group["latency_ms"]["counterfactual"]["max"] <= group["latency_ms"]["verify"]["max"]
    # Two retries of 100 ms each, and only in the group that asks for them.
    assert failed["latency_ms"]["collect"]["p50"] >= 200 > normal["latency_ms"]["total"]["p50"]
    text = (tmp_path / "new" / "bench_latency.md").read_text()
    assert "Normal runs: PASS" in text and "injected tool failures: PASS" in text
    assert text in capsys.readouterr().out


def test_out_can_name_the_json_file(tmp_path):
    assert bench.main(["--runs", "1", "--failure-runs", "1", "--out", str(tmp_path / "b.json")]) == 0
    assert sorted(p.name for p in tmp_path.iterdir()) == ["b.json", "b.md"]


@pytest.mark.parametrize("flags, group", [
    (["--max-ms", "0.001"], "normal"), (["--max-failure-ms", "150"], "tool_failure")])
def test_a_slow_run_fails(flags, group, tmp_path, capsys):
    out = tmp_path / "b.json"
    assert bench.main(["--runs", "1", "--failure-runs", "1", "--out", str(out), *flags]) == 1
    groups = json.loads(out.read_text())["groups"]
    assert [name for name, g in groups.items() if not g["passed"]] == [group]
    assert "over the" in groups[group]["failures"][0]
    assert capsys.readouterr().out.rstrip().endswith("FAIL")


def test_one_error_among_good_runs_fails(monkeypatch, tmp_path):
    real, calls = pipeline.run_incident, []

    def flaky(**kwargs):
        calls.append(1)
        if len(calls) == 3:
            raise RuntimeError("boom")
        return real(**kwargs)

    monkeypatch.setattr(pipeline, "run_incident", flaky)
    group = bench.measure(4, False, 500)
    assert not group["passed"] and group["measured"] == 3
    assert group["failures"] == ["run 2 raised RuntimeError: boom"]


def test_every_run_failing_is_still_reported(monkeypatch, tmp_path):
    monkeypatch.setattr(pipeline, "run_incident", lambda **kwargs: 1 / 0)
    out = tmp_path / "b.json"
    assert bench.main(["--runs", "2", "--failure-runs", "1", "--out", str(out)]) == 1
    group = json.loads(out.read_text())["groups"]["normal"]
    assert group["latency_ms"]["total"] is None and len(group["failures"]) == 3


@pytest.mark.parametrize("change, problem", [
    (lambda r: r.update(provider="openrouter"), "did not run on the free stub"),
    (lambda r: r["usage"].update(cost_usd=0.01), "did not run on the free stub"),
    (lambda r: r["stages"].pop(), "did not finish every stage"),
    (lambda r: r["claims_shipped"].clear(), "shipped fewer than 8 claims"),
    (lambda r: r["claims_rejected"].pop(), "did not reject every injected false claim"),
    (lambda r: r["claims_rejected"][0].pop("counterfactual"), "without a counterfactual note"),
    (lambda r: r["claims_rejected"].append(r["claims_rejected"][0]), "did not time every counterfactual note"),
    (lambda r: r["degraded_notes"].append("tool x failed"), "did not absorb exactly the injected failures"),
])
def test_a_fast_but_wrong_run_fails(change, problem, change_report):
    change_report(change)
    group = bench.measure(1, False, 500)
    assert not group["passed"] and any(problem in failure for failure in group["failures"])


def test_failure_runs_must_really_absorb_failures(change_report):
    change_report(lambda r: r["degraded_notes"].clear())
    assert not bench.measure(1, True, 1500)["passed"]


def test_it_uses_the_stub_whatever_the_environment_says(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "not-a-key")
    assert bench.measure(1, False, 500)["passed"]


def test_the_pipeline_is_left_as_it_was():
    before = pipeline.counterfactual
    bench.measure(1, False, 500)
    assert pipeline.counterfactual is before


@pytest.mark.parametrize("flags", [["--runs", "0"], ["--failure-runs", "-1"], ["--max-ms", "nan"],
                                   ["--max-failure-ms", "0"]])
def test_bad_options_are_refused(flags):
    with pytest.raises(SystemExit) as stopped:
        bench.main(flags)
    assert stopped.value.code == 2


def test_it_will_not_push_out_saved_traces(monkeypatch):
    monkeypatch.setattr(bench.tracing.STORE, "database", object())
    with pytest.raises(SystemExit) as stopped:
        bench.main(["--runs", "1"])
    assert stopped.value.code == 2
