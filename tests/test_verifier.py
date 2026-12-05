from app import agents
from app.agents import Claim
from app.telemetry import TelemetryService


def _outputs():
    t = TelemetryService()
    out = {}
    for svc in ("payments-api", "checkout-api"):
        oid, data = t.get_health(svc)
        out[oid] = data
        oid, data = t.get_logs(svc)
        out[oid] = data
    out.update(t.get_all_metrics())
    oid, data = t.get_events()
    out[oid] = data
    return out


OUT = _outputs()


def test_tls_false_claim_rejected():
    c = Claim("x", "The outage was caused by the payments-db TLS certificate expiring.",
              "root_cause", ["logs:payments-api"], {"cause": "tls_expiry"})
    reason = agents.verify_claim(c, OUT)
    assert reason is not None and "29 days" in reason


def test_fabricated_citation_rejected():
    c = Claim("x", "Pool saturated.", "metric_change", ["metrics:does-not-exist"],
              {"metric": "pool_active", "from": 12, "to": 40})
    reason = agents.verify_claim(c, OUT)
    assert reason is not None and "fabricated citation" in reason


def test_wrong_number_rejected():
    c = Claim("x", "Retries rose to 500/min.", "metric_change", ["metrics:clients"],
              {"metric": "retry_attempts_per_min", "from": 40, "to": 500})
    assert agents.verify_claim(c, OUT) is not None


def test_uncited_claim_rejected():
    c = Claim("x", "Something happened.", "metric_change", [],
              {"metric": "pool_active", "from": 12, "to": 40})
    assert agents.verify_claim(c, OUT) is not None


def test_supported_claims_ship():
    good = [
        Claim("a", "deploy", "deploy", ["events:deploys"],
              {"service": "checkout-api", "version": "v2.14.0", "time": "02:07:41"}),
        Claim("b", "pool", "metric_change", ["metrics:pool"],
              {"metric": "pool_active", "from": 12, "to": 40}),
        Claim("c", "root cause", "root_cause",
              ["events:deploys", "logs:checkout-api", "metrics:clients", "metrics:pool"],
              {"cause": "retry_storm_pool_saturation"}),
    ]
    for c in good:
        assert agents.verify_claim(c, OUT) is None, c.id
