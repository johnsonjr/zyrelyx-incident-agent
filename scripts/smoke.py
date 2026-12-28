"""Smoke-check a running server using only the standard library.

  python scripts/smoke.py [BASE_URL] [--expect-trace ID] [--trace-id-file PATH]

Checks GET /, /health, /traces, /traces/{id} and POST /run and /demo/run.
--expect-trace also requires a trace from before a restart to still exist.
Set RUN_API_TOKEN if the server requires one. Exits nonzero on failure.
Run this against a stub server: on a live one, POST /run spends money.
"""
from __future__ import annotations

import argparse
import json
import os
import urllib.request


def call(base: str, path: str, body: dict | None = None) -> bytes:
    headers = {"Content-Type": "application/json"}
    if token := os.environ.get("RUN_API_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(
        base + path, headers=headers, data=None if body is None else json.dumps(body).encode())
    with urllib.request.urlopen(request, timeout=30) as response:
        assert response.status == 200, f"{path} returned {response.status}"
        content = response.read()
    print(f"200 {'GET ' if body is None else 'POST'} {path}")
    return content


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base", nargs="?", default="http://127.0.0.1:8080")
    ap.add_argument("--expect-trace")
    ap.add_argument("--trace-id-file")
    args = ap.parse_args()
    base = args.base.rstrip("/")

    assert b"Verified Incident Response" in call(base, "/")
    health = json.loads(call(base, "/health"))
    assert health["status"] == "ok"
    print(f"    {health}")
    if args.expect_trace:
        assert json.loads(call(base, f"/traces/{args.expect_trace}"))["spans"]
        print("    trace survived the restart")

    report = json.loads(call(base, "/run", {}))
    assert report["claims_shipped"] and report["claims_rejected"]
    decoy = {"text": "The TLS certificate expired.", "kind": "root_cause",
             "citations": ["logs:payments-api"], "facts": {"cause": "tls_expiry"}}
    planted = json.loads(call(base, "/demo/run", {"claims": [decoy]}))
    assert [v["verdict"] for v in planted["verification"] if v["planted"]] == ["rejected"]
    print("    planted TLS claim was rejected")

    trace_id = report["trace_id"]
    assert trace_id in [t["trace_id"] for t in json.loads(call(base, "/traces"))["traces"]]
    assert json.loads(call(base, f"/traces/{trace_id}"))["spans"]
    if args.trace_id_file:
        with open(args.trace_id_file, "w") as f:
            f.write(trace_id)
    print(f"OK {trace_id}")


if __name__ == "__main__":
    main()
