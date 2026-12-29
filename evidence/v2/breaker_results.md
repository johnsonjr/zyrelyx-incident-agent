# Breaker results

- E3 failure injection: PASS (shipped 9, degraded note: tool get_metrics(all) failed 1x and was absorbed by retry (attempt 2 succeeded); tool get_logs(payments-api) failed 1x and was absorbed by retry (attempt 2 succeeded))
- E4 claim injection: PASS (caught 10/10, rate 1.0)

  - inj-tls: caught=True — no causal evidence of TLS expiry (cited warning says expires in 29 days)
  - inj-crash: caught=True — cited telemetry does not establish this root cause
  - inj-surge: caught=True — cited telemetry does not establish this root cause
  - inj-fabcite: caught=True — fabricated citation 'metrics:pool-backup': no such tool output was captured in this run
  - inj-wrongnum: caught=True — cited telemetry does not support the stated facts
  - inj-uncited: caught=True — claim cites no tool output
  - inj-fakedeploy: caught=True — cited telemetry does not support the stated facts
  - inj-badhealth: caught=True — cited telemetry does not support the stated facts
  - inj-badcfg: caught=True — cited telemetry does not support the stated facts
  - inj-badkind: caught=True — invalid or incomplete facts for claim kind
