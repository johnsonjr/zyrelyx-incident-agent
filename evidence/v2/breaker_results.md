# Breaker results

Deterministic run. No LLM calls.

- E3 failure injection: PASS (shipped 9, degraded note: tool get_metrics(all) failed 1x and was absorbed by retry (attempt 2 succeeded); tool get_logs(payments-api) failed 1x and was absorbed by retry (attempt 2 succeeded))
- E4 claim injection: PASS (caught 10/10)
- E7 mutation: PASS (rejected 225/225 mutants of 9 supported claims)
- E8 counterfactual control: PASS (same TLS claim: INC-001-payments-pool no causal evidence of TLS expiry (cited warning says expires in 29 days); INC-002-payments-tls-expiry supported)

| planted claim | caught | rule | reason |
|---|---|---|---|
| inj-tls | True | unsupported_root_cause | no causal evidence of TLS expiry (cited warning says expires in 29 days) |
| inj-crash | True | unsupported_root_cause | cited telemetry does not establish this root cause |
| inj-surge | True | unsupported_root_cause | cited telemetry does not establish this root cause |
| inj-fabcite | True | fabricated_citation | fabricated citation 'metrics:pool-backup' |
| inj-wrongnum | True | contradicted_facts | cited telemetry does not support the stated facts |
| inj-uncited | True | uncited | claim cites no tool output |
| inj-fakedeploy | True | contradicted_facts | cited telemetry does not support the stated facts |
| inj-badhealth | True | contradicted_facts | cited telemetry does not support the stated facts |
| inj-badcfg | True | contradicted_facts | cited telemetry does not support the stated facts |
| inj-badkind | True | invalid_facts | invalid or incomplete facts for claim kind |
