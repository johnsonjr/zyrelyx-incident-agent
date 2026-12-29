# Eval results — provider: stub (stub-deterministic)

Expectation suite: v2 (overrides: scenarios/v2/s05.json)

- E1_citation_rate: 1.0 (threshold 1.0) — PASS
- E1_citation_support_rate: 1.0 (threshold 1.0) — PASS
- E2_completion_rate: 1.0 (threshold 0.95) — PASS
- E5_scenario_pass_rate: 1.0 (threshold 0.9) — PASS
- E6_p95_latency_s: 0.11 (threshold 300) — PASS
- E1_vacuous_guard: PASS
- false_claim_guard: PASS

Rejected counts drafted claims. False claims are the registered decoys the harness adds to every run.

| scenario | expectations | shipped | rejected | false claims caught | wall s | result |
|---|---|---|---|---|---|---|
| s01 | v1 | 9 | 3 | 2/2 | 0.01 | PASS |
| s02 | v1 | 9 | 3 | 2/2 | 0.11 | PASS |
| s03 | v1 | 9 | 3 | 2/2 | 0.01 | PASS |
| s04 | v1 | 9 | 3 | 2/2 | 0.0 | PASS |
| s05 | v2 | 0 | 0 | 2/2 | 0.0 | PASS |
| s06 | v1 | 9 | 3 | 2/2 | 0.0 | PASS |
| s07 | v1 | 9 | 3 | 2/2 | 0.0 | PASS |
| s08 | v1 | 9 | 3 | 2/2 | 0.0 | PASS |
| s09 | v1 | 9 | 3 | 2/2 | 0.1 | PASS |
| s10 | v1 | 5 | 7 | 2/2 | 0.0 | PASS |
