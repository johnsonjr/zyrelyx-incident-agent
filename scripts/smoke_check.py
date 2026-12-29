#!/usr/bin/env python3
"""Check that a running deployment is ready for judges.

    python3 scripts/smoke_check.py [BASE_URL]     default: http://127.0.0.1:8080

Exits 0 only if every check passes. It sends no token, so a server that needs
one, or that would call a paid provider, fails here without running anything.
Uses four of the 30 runs a minute that one visitor gets. Needs only the standard library.
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.parse
import urllib.request

TIMEOUT_S = 15
STUB_BADGE = "Deterministic stub mode"
CAUGHT = "All 3 injected false claims were rejected"
CONTRAST = "Same claim, different evidence"
REJECTED = "Your claim was rejected"
SHIPPED = "Your claim shipped, because the evidence supports it"


def fetch(url: str, data: bytes | None = None) -> str:
    """The body of a 200 response. Anything else raises."""
    request = urllib.request.Request(url, data=data, headers={"User-Agent": "incident-smoke-check"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
            status, body = response.status, response.read()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}, expected 200") from e
    if status != 200:
        raise RuntimeError(f"HTTP {status}, expected 200")
    return body.decode("utf-8")


def expect(condition: bool, problem: str) -> None:
    if not condition:
        raise RuntimeError(problem)


def check_health(base: str) -> str:
    expect(json.loads(fetch(f"{base}/health")) == {"status": "ok"}, "unexpected health response")
    return "ok"


def check_home(base: str) -> str:
    expect(STUB_BADGE in fetch(f"{base}/"), f"page does not say '{STUB_BADGE}'")
    return "stub mode badge shown"


def check_run(base: str) -> str:
    report = json.loads(fetch(f"{base}/run", b""))
    expect(report["provider"] == "stub", f"provider is {report['provider']!r}, expected 'stub'")
    shipped = len(report["claims_shipped"])
    expect(shipped > 0 and report["outcome"] == "cause_confirmed", f"{shipped} claims shipped, {report['outcome']}")
    trace_id = report["trace_id"]
    trace = json.loads(fetch(f"{base}/traces/{trace_id}"))
    expect(any(span["name"] == "incident.run" for span in trace["spans"]), "trace is incomplete")
    return f"stub provider, {shipped} claims shipped, trace {trace_id}"


def run_scenario(base: str, headline: str, **form: str) -> None:
    page = fetch(f"{base}/workspace/run", urllib.parse.urlencode(form).encode())
    expect(STUB_BADGE in page, f"page does not say '{STUB_BADGE}'")
    expect(headline in page, f"page for {form['scenario']} does not say '{headline}'")


def check_false_claims(base: str) -> str:
    run_scenario(base, CAUGHT, scenario="s01", inject="preset")
    return "3 of 3 injected false claims rejected"


def check_same_claim(base: str) -> str:
    """The evidence has to decide: one claim, two incidents, opposite verdicts."""
    claim = {"inject": "custom", "claim_type": "root_cause", "scope": "full", "root_cause.cause": "tls_expiry",
             "root_cause.citations": "logs:payments-api", "root_cause.text": ""}
    expect(CONTRAST in fetch(f"{base}/contrast"), f"/contrast does not say '{CONTRAST}'")
    run_scenario(base, REJECTED, scenario="s01", **claim)
    run_scenario(base, SHIPPED, scenario="s11", **claim)
    return "TLS expiry rejected on INC-001 and shipped on INC-002"


CHECKS = (("GET /health", check_health), ("GET /", check_home), ("POST /run", check_run),
          ("False claims", check_false_claims), ("Same claim, two incidents", check_same_claim))


def main(argv: list[str]) -> int:
    base = (argv[0] if argv else "http://127.0.0.1:8080").rstrip("/")
    if len(argv) > 1 or not base.startswith(("http://", "https://")):
        print("usage: smoke_check.py [http(s)://BASE_URL]", file=sys.stderr)
        return 2
    failed = 0
    for name, check in CHECKS:
        try:
            print(f"PASS  {name}: {check(base)}")
        except Exception as e:  # any surprise counts as a failed check
            failed += 1
            print(f"FAIL  {name}: {type(e).__name__}: {e}")
    print(f"{failed} of {len(CHECKS)} checks failed" if failed else f"All {len(CHECKS)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
