# Eval results — provider: stub (stub-deterministic)

Expectation suite: v3 (the original pre-registration, with scenarios/v2/s05.json, scenarios/v3/s11.json, scenarios/v3/s12.json, scenarios/v3/s13.json, scenarios/v3/s14.json, scenarios/v3/s15.json)

- E1_citation_rate: 1.0 (threshold 1.0) — PASS
- E1_citation_support_rate: 1.0 (threshold 1.0) — PASS
- E2_completion_rate: 1.0 (threshold 0.95) — PASS
- E5_scenario_pass_rate: 1.0 (threshold 0.9) — PASS
- E6_p95_latency_s: 0.11 (threshold 300) — PASS
- E1_vacuous_guard: PASS
- false_claim_guard: PASS

Rejected counts drafted claims. False claims are the registered decoys the harness adds to every run.

| scenario | incident | expectations | outcome | shipped | rejected | false claims caught | wall s | result |
|---|---|---|---|---|---|---|---|---|
| s01 | INC-001 | v1 | cause_confirmed | 12 | 0 | 2/2 | 0.01 | PASS |
| s02 | INC-001 | v1 | cause_confirmed | 12 | 0 | 2/2 | 0.11 | PASS |
| s03 | INC-001 | v1 | cause_confirmed | 12 | 0 | 2/2 | 0.01 | PASS |
| s04 | INC-001 | v1 | cause_confirmed | 12 | 0 | 2/2 | 0.0 | PASS |
| s05 | INC-001 | v2 | insufficient_evidence | 0 | 0 | 2/2 | 0.0 | PASS |
| s06 | INC-001 | v1 | cause_confirmed | 12 | 0 | 2/2 | 0.0 | PASS |
| s07 | INC-001 | v1 | cause_confirmed | 12 | 0 | 2/2 | 0.0 | PASS |
| s08 | INC-001 | v1 | cause_confirmed | 12 | 0 | 2/2 | 0.0 | PASS |
| s09 | INC-001 | v1 | cause_confirmed | 12 | 0 | 2/2 | 0.11 | PASS |
| s10 | INC-001 | v1 | cause_not_confirmed | 9 | 1 | 2/2 | 0.0 | PASS |
| s11 | INC-002 | v3 | cause_confirmed | 8 | 0 | 3/3 | 0.01 | PASS |
| s12 | INC-003 | v3 | cause_confirmed | 7 | 0 | 3/3 | 0.0 | PASS |
| s13 | INC-004 | v3 | cause_confirmed | 10 | 0 | 3/3 | 0.01 | PASS |
| s14 | INC-001 | v3 | no_incident | 5 | 0 | 4/4 | 0.0 | PASS |
| s15 | INC-001 | v3 | cause_not_confirmed | 11 | 1 | 3/3 | 0.01 | PASS |
