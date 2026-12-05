from app.telemetry import TelemetryService, ToolError


def test_deterministic_outputs():
    a, b = TelemetryService(), TelemetryService()
    assert a.get_all_metrics() == b.get_all_metrics()
    assert a.get_logs("payments-api") == b.get_logs("payments-api")
    assert a.get_events() == b.get_events()


def test_stable_output_ids():
    t = TelemetryService()
    oid, _ = t.get_health("payments-api")
    assert oid == "health:payments-api"
    assert set(t.get_all_metrics()) == {"metrics:pool", "metrics:http", "metrics:clients"}


def test_decoy_warn_present():
    _, logs = TelemetryService().get_logs("payments-api", level="WARN")
    assert any("expires in 29 days" in e["msg"] for e in logs)


def test_injection_fails_once_then_recovers():
    t = TelemetryService(inject=True)
    try:
        t.get_all_metrics()
        raise AssertionError("expected ToolError")
    except ToolError as e:
        assert e.status == 429
    t.get_all_metrics()  # second call succeeds
    try:
        t.get_logs("payments-api")
        raise AssertionError("expected ToolError")
    except ToolError as e:
        assert e.status == 500
    t.get_logs("payments-api")  # recovers
