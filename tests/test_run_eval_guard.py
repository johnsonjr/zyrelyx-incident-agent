"""E1 vacuous-truth guard: a suite that ships zero claims must FAIL E1,
not pass it by default."""
import eval.run_eval as run_eval
from app.routing import no_telemetry


def _empty_report(alert):
    return {"claims_shipped": [], "claims_rejected": [],
            "degraded_mode": None, "tool_outputs": {},
            "routing_decisions": no_telemetry("adaptive")}


def test_zero_shipped_claims_fails_e1(monkeypatch):
    monkeypatch.setattr(run_eval, "run_incident",
                        lambda alert, client=None, inject=False,
                        failure_point=None, extra_claims=None: _empty_report(alert))
    data = run_eval.run_suite("stub")
    assert data["claims_total_shipped"] == 0
    assert data["metrics"]["E1_citation_rate"] == 0.0
    assert data["metrics"]["E1_citation_support_rate"] == 0.0
    assert data["verdicts"]["E1_citation_rate"] is False
    assert data["verdicts"]["E1_citation_support_rate"] is False
    assert data["all_pass"] is False
    assert data["guards"]["E1_vacuous_guard"].startswith("FAIL")


def test_real_suite_passes_guard():
    data = run_eval.run_suite("stub")
    assert data["claims_total_shipped"] > 0
    assert data["guards"]["E1_vacuous_guard"] == "PASS"
    assert data["metrics"]["E1_citation_rate"] == 1.0
