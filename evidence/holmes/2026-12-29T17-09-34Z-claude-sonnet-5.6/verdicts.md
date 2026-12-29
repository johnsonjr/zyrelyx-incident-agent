# Verified Holmes: 12 of 12 claims shipped

**live Holmes run**

HolmesGPT 0.50.0 with openrouter/anthropic/claude-sonnet-5.6, 2026-12-29T17:09:34Z. Model calls: 2. Cost: $0.0465.

Incident INC-001-payments-pool. Evidence opened: health:payments-api, health:checkout-api, metrics:pool, metrics:http, metrics:clients, logs:payments-api, logs:checkout-api, events:deploys. Never opened: none.

## Shipped

The report text is rebuilt from the evidence. The claim's own wording is beside it.

| Claim | In the report | As claimed | Evidence |
| --- | --- | --- | --- |
| h1 | checkout-api v2.14.0 deployed at 02:07:41 UTC. | checkout-api v2.14.0 was deployed at 02:07:41, about 20 seconds before the minute in which retry traffic to payments-api jumped. | events:deploys |
| h2 | checkout-api logs recorded max_retries=5. | At startup the new checkout-api release logged a retry policy of max_retries=5. | logs:checkout-api |
| h3 | checkout-api logs recorded backoff_ms=0. | The same retry policy has backoff_ms=0, so failed calls are retried with no delay. | logs:checkout-api |
| h4 | payments-api retry_attempts_per_min: baseline average 40.75, incident peak 3920. | Retry attempts rose from about 41 per minute to as high as 3920 per minute from 02:08. | metrics:clients |
| h5 | payments-api pool_active: baseline average 12.75, incident peak 40. | Active connections in the payments-api pool rose from an average of 12.75 to 40, the limit shown in its logs, and stayed there from 02:11. | metrics:pool |
| h6 | payments-api pool_wait: baseline average 0, incident peak 145. | Requests waiting for a pool connection rose from 0 to as high as 145, while database CPU stayed flat at 34-36%. | metrics:pool |
| h7 | payments-api error_rate_5xx_pct: baseline average 0.1, incident peak 18.4. | payments-api 5xx rate rose from 0.1% to as high as 18.4%, starting at 02:12 and staying above the alert's 10% threshold through the last reading at 02:29. | metrics:http |
| h8 | payments-api p99_ms: baseline average 214.4, incident peak 4800. | payments-api p99 latency rose from about 214 ms to as high as 4800 ms. | metrics:http |
| h9 | payments-api logged 'connection acquire timeout after 5000ms pool=40/40' at 02:12:00 UTC. | From 02:12 payments-api logged repeated connection acquire timeouts with the pool full at 40/40. | logs:payments-api |
| h10 | payments-api returned non-200 status in 7 of 16 cited health samples. | payments-api health checks were degraded from 02:12, intermittently returning 503 with db_pool exhausted. | health:payments-api |
| h11 | Likely cause: checkout-api v2.14.0 deployed with backoff_ms=0, followed by elevated retries and payments-api pool saturation. | The most likely cause is that checkout-api v2.14.0's zero-backoff retries created a retry storm that exhausted the payments-api connection pool; roll back that release or add exponential backoff with jitter and a lower retry cap (the evidence does not show what first triggered the retries). | events:deploys, logs:checkout-api, metrics:clients, metrics:pool |
| h12 | checkout-api returned HTTP 200 in all 16 cited samples. | checkout-api's own health checks stayed at 200 through 02:30, but this does not show whether customers' checkouts succeeded, which was not verified. | health:checkout-api |

## Rejected

| Claim | As claimed | Why it was rejected | What would change the verdict |
| --- | --- | --- | --- |
