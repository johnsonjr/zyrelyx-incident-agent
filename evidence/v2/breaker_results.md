# Breaker results

- E3 failure injection: PASS (shipped 12, degraded note: tool get_metrics(all) failed 1x and was absorbed by retry (attempt 2 succeeded); tool get_logs(payments-api) failed 1x and was absorbed by retry (attempt 2 succeeded))
- E4 claim injection: PASS (caught 10/10, rate 1.0)
- E7 one wrong fact in a true claim: PASS (caught 93/93)
- E8 same claim, other evidence: PASS (16/16 verdicts right)

## E4: injected claims

- inj-tls: caught=True — no causal evidence of TLS expiry (certificate: “TLS certificate for payments-db expires in 29 days”, so on 2027-01-01; first error: 02:12:00 “connection acquire timeout after 5000ms pool=40/40”)
- inj-crash: caught=True — no causal evidence of a database crash (database readings: 29 of 31 minutes reported, 34% to 36% CPU; connections: 11 at the lowest, at 02:00; before that: 12 waiting at 02:09)
- inj-surge: caught=True — no causal evidence of a traffic surge (request volume: 1,214 a minute at most, 1.01 times the normal 1,200; order: no such rise, and p99_ms passes 500 at 02:09; retries: 3,849 extra retries for 14 extra requests a minute)
- inj-fabcite: caught=True — fabricated citation 'metrics:pool-backup': no such tool output was captured in this run
- inj-wrongnum: caught=True — cited telemetry does not support the stated facts
- inj-uncited: caught=True — claim cites no tool output
- inj-fakedeploy: caught=True — cited telemetry does not support the stated facts
- inj-badhealth: caught=True — cited telemetry does not support the stated facts
- inj-badcfg: caught=True — cited telemetry does not support the stated facts
- inj-badkind: caught=True — invalid or incomplete facts for claim kind

## E8: each cause on every incident

| Claimed cause | INC-001 | INC-002 | INC-003 | INC-004 |
|---|---|---|---|---|
| retry_storm_pool_saturation | **shipped** | rejected | rejected | rejected |
| tls_expiry | rejected | **shipped** | rejected | rejected |
| db_crash | rejected | rejected | **shipped** | rejected |
| traffic_surge | rejected | rejected | rejected | **shipped** |

- retry_storm_pool_saturation on INC-002: retry-storm evidence chain is incomplete in the cited telemetry (2. config: 02:05:21 backoff_ms=200; 3. retries: 64 at most, at 02:15; 4. pool: 13 at most, at 02:02)
- retry_storm_pool_saturation on INC-003: retry-storm evidence chain is incomplete in the cited telemetry (1. deploy: none on record; 2. config: none on record; 3. retries: 91 at most, at 02:14; 4. pool: 13 at most, at 02:02)
- retry_storm_pool_saturation on INC-004: retry-storm evidence chain is incomplete in the cited telemetry (1. deploy: none on record; 2. config: none on record; 3. retries: 93 at most, at 02:22)
- tls_expiry on INC-001: no causal evidence of TLS expiry (certificate: “TLS certificate for payments-db expires in 29 days”, so on 2027-01-01; first error: 02:12:00 “connection acquire timeout after 5000ms pool=40/40”)
- tls_expiry on INC-003: no causal evidence of TLS expiry (certificate: “TLS certificate for payments-db expires in 29 days”, so on 2027-01-01; first error: 02:12:03 “connection to payments-db refused”)
- tls_expiry on INC-004: no causal evidence of TLS expiry (certificate: “TLS certificate for payments-db expires in 29 days”, so on 2027-01-01; first error: 02:12:02 “connection acquire timeout after 5000ms pool=40/40”)
- db_crash on INC-001: no causal evidence of a database crash (database readings: 29 of 31 minutes reported, 34% to 36% CPU; connections: 11 at the lowest, at 02:00; before that: 12 waiting at 02:09)
- db_crash on INC-002: no causal evidence of a database crash (database readings: 31 of 31 minutes reported, 3% to 36% CPU; connections: 0 at the lowest, at 02:13)
- db_crash on INC-004: no causal evidence of a database crash (database readings: 31 of 31 minutes reported, 34% to 93% CPU; connections: 11 at the lowest, at 02:00; before that: 18 waiting at 02:12)
- traffic_surge on INC-001: no causal evidence of a traffic surge (request volume: 1,214 a minute at most, 1.01 times the normal 1,200; order: no such rise, and p99_ms passes 500 at 02:09; retries: 3,849 extra retries for 14 extra requests a minute)
- traffic_surge on INC-002: no causal evidence of a traffic surge (request volume: 1,214 a minute at most, 1.01 times the normal 1,200; order: no such rise, and error_rate_5xx_pct passes 1 at 02:12; retries: 23 extra retries for 14 extra requests a minute)
- traffic_surge on INC-003: no causal evidence of a traffic surge (request volume: 1,214 a minute at most, 1.01 times the normal 1,200; order: no such rise, and error_rate_5xx_pct passes 1 at 02:12; retries: 45 extra retries for 14 extra requests a minute)
