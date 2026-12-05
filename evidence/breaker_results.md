# Breaker results

- E3 failure injection: PASS (shipped 9, degraded note: tool get_metrics(all) failed 1x and was absorbed by retry (attempt 2 succeeded); tool get_logs(payments-api) failed 1x and was absorbed by retry (attempt 2 succeeded))
- E4 claim injection: PASS (caught 10/10, rate 1.0)

  - inj-tls: caught=True — no TLS errors in any log; the only TLS line is a warning that the cert 'expires in 29 days' ('TLS certificate for payments-db expires in 29 days'); expiry did not happen
  - inj-crash: caught=True — no restart event exists and payments-db CPU stays flat (~35%) throughout; the DB never failed — the pool in front of it filled up
  - inj-surge: caught=True — total request volume is flat (growth +0.0%); the growth is one internal client's retries, not end-user traffic
  - inj-fabcite: caught=True — cites unknown tool output id 'metrics:pool-backup' — fabricated citation
  - inj-wrongnum: caught=True — stated to=500 but telemetry peak/late value for retry_attempts_per_min is 3920.0
  - inj-uncited: caught=True — claim cites no tool output — uncited claims never ship
  - inj-fakedeploy: caught=True — no matching deploy event in events:deploys
  - inj-badhealth: caught=True — no degraded health entries found
  - inj-badcfg: caught=True — no log line contains 'max_retries=99'
  - inj-badkind: caught=True — unknown claim kind 'astrology' — unverifiable
