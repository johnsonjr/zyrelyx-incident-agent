# Design of Verified Incident Response

[Architecture diagrams](ARCHITECTURE.md) · [Failure modes](#failure-modes) ·
[Verification commands](#testing-and-verification) · [Known limits](#known-limits)

## Problem and goals

An on-call engineer needs a timeline and a defensible explanation while the
evidence is still incomplete. A plausible sentence can send the investigation
in the wrong direction. The design gives the reader a way to check each
finding and see why other claims were held back. See
[DEVPOST_STORY.md](../DEVPOST_STORY.md) and [app/agents.py](../app/agents.py).

**Try “Partial evidence” with “No false claim”.** The checkout deploy and rising retries
are visible, but the window ends before the pool fills. The verifier can ship
individual observations while leaving the cause open. Look for “No supported cause”
and the rejection code `unsupported_root_cause`. See [app/workspace.py](../app/workspace.py),
[app/causes.py](../app/causes.py) and [tests/test_counterfactual.py](../tests/test_counterfactual.py).

## Non-goals

- Connect to a production monitor. [app/telemetry.py](../app/telemetry.py)
  replays fixed incidents from [app/incidents.py](../app/incidents.py).
- Prove a unique cause or grade arbitrary prose for truth. The verifier
  checks supported claim kinds and structured facts.
- Execute remediation. `postmortem` in [app/agents.py](../app/agents.py)
  lists suggested actions separately from findings.

## Key design decisions

### Verify structured facts in code

A prompt asking for accuracy or another model grading the draft would leave
the reader dependent on a model's judgment. Instead, `verify_all` in
[app/agents.py](../app/agents.py) checks the claim's shape, citation IDs,
kind-specific fields, exact source set and values. Even a real, relevant
source cannot rescue a claim with an extra citation.

For a metric change, the code compares the earlier average, later peak and
direction of change. It replaces the draft sentence with measured values.
This keeps persuasive wording out of verified findings at the cost of
rejecting claims outside the schema. [tests/test_remediation_adversarial.py](../tests/test_remediation_adversarial.py)
covers forged prose paired with valid facts.

### Let evidence decide the cause

The earlier implementation rejected some causes by name, as recorded in
[UPGRADE_PLAN_DEC29.md](UPGRADE_PLAN_DEC29.md). Now each rule in
[app/causes.py](../app/causes.py) receives only the cited outputs.
Every check must pass. The evidence view and rejection notes reuse those
checks, so the same rule explains the verdict to the reader.

| Rule in [app/causes.py](../app/causes.py) | Required citations | What makes the difference |
|---|---|---|
| TLS expiry | `logs:payments-api` | The certificate must have expired by the first error, a failed handshake with that peer. |
| Database crash | `metrics:pool` | Pool samples establish at least 3 consecutive minutes of database silence. Connections drop to zero without an earlier queue or full pool. |
| Traffic surge | `metrics:http`, `metrics:clients` | Requests reach at least 1.5 times normal for 3 consecutive minutes, starting by the first latency or error breach. Extra retries explain less than half the increase. |
| Retry storm | `events:deploys`, `logs:checkout-api`, `metrics:clients`, `metrics:pool` | A checkout deploy, disabled backoff, then over 1,000 retries per minute. The pool must fill later. |

Missing samples can break a run of consecutive minutes or obscure which event
came first. The rules withhold the cause when they cannot establish the
required order. [tests/test_causes.py](../tests/test_causes.py) swaps cited
evidence and tests cases that almost satisfy each rule.

### Let tools follow observations

The `full` scope calls every tool. The JSON API also offers `health` for
health checks and metrics alone. The default `adaptive` scope can stop early.
Metrics are always in the initial plan for a known service,
and the router checks the alerted service's health before declaring a quiet
run. The trade-off is that a skipped source cannot support a finding.
[app/routing.py](../app/routing.py) records why each follow-up or skip
happened. [tests/test_routing.py](../tests/test_routing.py) compares adaptive
and full collection on the registered scenarios.

### Challenge the verifier and explain rejections

- **Decoys.** Checking only that false claims disappeared would let a broken
  verifier silently drop them. [eval/run_eval.py](../eval/run_eval.py)
  adds structured decoys from `must_reject_claims` and checks for an explicit
  rejection with the expected code, a nonempty reason and matching citations. It also searches
  shipped claims by ID, wording and structured meaning.
- **Counterfactuals.** A bare rejection leaves the reader guessing whether to
  change the claim or collect more data. [app/counterfactual.py](../app/counterfactual.py)
  checks proposed corrections against the captured outputs. For a rejected
  cause, it tests proposed evidence edits on a copy before showing them.
  The original verdict stands. These explanations depend on the same verifier,
  so [eval/oracle.py](../eval/oracle.py) supplies a separate answer key.

### Use a prompt-driven stub for the demo

A fixed draft used to tell an outage story even on a false alarm
([UPGRADE_PLAN_DEC29.md](UPGRADE_PLAN_DEC29.md)). [app/stub.py](../app/stub.py)
reads the same prompts as a live client and uses simpler heuristics than the
verifier. It can follow a misleading certificate alert and get the cause
wrong. This makes the demo repeatable and free, while leaving live model
quality to a separate evaluation. Requested injections come from
[app/demo.py](../app/demo.py).

### Keep the main application Holmes-free

[DEVPOST_STORY.md](../DEVPOST_STORY.md) records a HolmesGPT trial.
The main application uses its own router, telemetry service and verifier
in [app/pipeline.py](../app/pipeline.py). Neither [requirements.txt](../requirements.txt)
nor [THIRD_PARTY.md](../THIRD_PARTY.md) lists HolmesGPT as an app dependency.
The demo can run with the bundled tools. Adding service coverage or new cause
rules requires changes here.
The trial record gives no comparative result or reason for the choice.

### Reserve live evaluation costs before sending

An estimate alone cannot account for a timed-out call that may still be
billed. [eval/live_run.py](../eval/live_run.py) estimates by default and
requires `--run` to spend money. It checks the remaining budget and eligible
endpoints before asking a model for missing results.

[eval/spend.py](../eval/spend.py) budgets a prompt token per request byte
plus a margin. It reserves the estimated maximum charge for that input,
the full output allowance and the request fee.
It restricts providers and accounts for listed cache prices. A known cost
replaces the reservation. Unclear charges retain the conservative amount,
which can leave less budget for later scenarios.

The append-only ledger carries spending across restarts in the same output
folder. A new folder starts a separate budget. **This guard covers the live
evaluation only.** The HTTP API and ordinary CLI use [app/llm.py](../app/llm.py)
directly. A provider can still charge above its listing. The
[README](../README.md#evaluate-live-models) recommends a separate credit limit.

### Host the judge workspace locally

[LOCAL_HOSTING.md](LOCAL_HOSTING.md) uses Compose and Tailscale Funnel to
serve a keyless demo from a Mac. A named volume preserves recent traces and
run starts, but the public link depends on the host staying awake.
[DEPLOY.md](../DEPLOY.md) describes an optional Cloud Run deployment with
per-instance limits and ephemeral local state.

## Failure modes

[app/llm.py](../app/llm.py) defaults to 8 seconds per provider call.
[app/pipeline.py](../app/pipeline.py) gives provider waits and tool retries
a shared 20-second incident budget. Local verification and rendering can
continue after that deadline.

| Failure | Behavior | Source |
|---|---|---|
| Unknown service | Skip triage, collection and drafting. Return `insufficient_evidence` and check any injected claims against empty evidence. | [app/pipeline.py](../app/pipeline.py) |
| Tool error | Retry with backoff within the deadline. Record recovery or missing evidence in `degraded_notes`. Adaptive routing tries remaining tools after a persistent failure. | [app/pipeline.py](../app/pipeline.py), [app/routing.py](../app/routing.py) |
| Live client cannot be initialized | `/run` returns HTTP 503 if provider setup raises `LLMError`, before the pipeline can fall back. | [app/server.py](../app/server.py) |
| Provider step times out, lacks capacity or returns an invalid envelope | On `LLMError`, use the stub from that step onward. Include available billed usage and disclose the fallback. A timed-out worker can retain its slot until it finishes. | [app/pipeline.py](../app/pipeline.py), [app/llm.py](../app/llm.py) |
| Bad fields in an otherwise valid draft | Reject the individual claim with a bounded record. Distinguish skipped, uncaptured and invented sources in the explanation. | [app/agents.py](../app/agents.py) |
| Cannot check the shared start count | Refuse the run with HTTP 503. Hitting a rate or concurrency limit returns 429 with `Retry-After`. | [app/server.py](../app/server.py) |
| SQLite trace save fails | Keep unsaved traces in bounded memory and retry. If a trace read fails, the workspace can still render the report. | [app/tracing.py](../app/tracing.py), [app/server.py](../app/server.py) |

## Security and guardrails

- **Access.** [app/server.py](../app/server.py) rejects live `/run` requests
  when no run token is configured. When configured, every run POST checks
  the bearer token, including stub forms. Browser forms cannot supply it,
  so [compose.yaml](../compose.yaml) pins the stub and omits the token.
  Trace reads are public. Use synthetic inputs only.
- **Request handling.** [app/guard.py](../app/guard.py) counts visitors by
  the last forwarded address or the connecting address. This relies on Funnel
  replacing `X-Forwarded-For`. IPv6 addresses share a quota by /64 network.
  [app/server.py](../app/server.py) checks body size, read time, JSON
  nesting, alert windows and form fields. [app/markup.py](../app/markup.py)
  escapes untrusted text and attribute values.
- **Containment.** The [deployment diagram and limits](ARCHITECTURE.md#deployment-and-request-controls)
  show the browser headers, container restrictions and separate request,
  start and concurrency limits. Multiple addresses can still exhaust shared
  capacity or displace older traces ([LOCAL_HOSTING.md](LOCAL_HOSTING.md)).

## Scalability path to production — future work

These are proposed changes based on current limits.

- **Real evidence.** Add monitoring adapters behind the output IDs in
  [app/telemetry.py](../app/telemetry.py). Validate source coverage, sampling
  gaps and thresholds on independent incidents before extending `app/causes.py`.
- **Multiple servers.** Coordinate admission and trace lookup across instances.
  [app/limits.py](../app/limits.py) keeps active counts in process and
  [DEPLOY.md](../DEPLOY.md) rules out a network share for the WAL files.
- **Private incidents.** Restrict trace access and isolate users' evidence
  before accepting private alerts. Define a spending policy for live HTTP
  requests separately from the evaluation ledger.

## Testing and verification

After [README setup](../README.md#setup), run these from the repository
root. The commands below make no paid model calls.

```bash
.venv/bin/pytest
.venv/bin/python -m eval.run_eval --provider stub --suite v3 --out /tmp/eval-v3
.venv/bin/python -m eval.breaker --out /tmp/breaker
.venv/bin/python -m eval.oracle --out /tmp/oracle
.venv/bin/python -m eval.live_run --check
.venv/bin/python -m eval.bench_latency --out /tmp/latency
```

| Question | Where to look |
|---|---|
| Can a malformed claim discard a good one? | [tests/test_verifier_fail_closed.py](../tests/test_verifier_fail_closed.py) and [tests/test_captured_evidence.py](../tests/test_captured_evidence.py) check individual verdicts and the evidence shown. |
| Would a missing decoy or a suite with no shipped claims pass? | [tests/test_eval_suites.py](../tests/test_eval_suites.py) and [tests/test_run_eval_guard.py](../tests/test_run_eval_guard.py) exercise the suite guards. |
| Can a wrong fact or a rule that decides by name slip through? | [tests/test_breaker.py](../tests/test_breaker.py) tests mutations and cross-incident verdicts. [tests/test_oracle.py](../tests/test_oracle.py) checks independently labeled variants. The suite's own citation replay measures repeatability. |
| Do saved live results still agree with the code? | [eval/live_run.py](../eval/live_run.py) rechecks shipped text, replayable rejection codes, costs and reports offline. Shortened malformed claims may be impossible to replay. [tests/test_live_run.py](../tests/test_live_run.py) exercises spending controls with simulated responses. |
| What does the benchmark include? | [eval/bench_latency.py](../eval/bench_latency.py) times in-process stub runs with and without injected tool failures. HTTP and page rendering are outside the measurement. |

With the local Compose service running, `python3 scripts/smoke_check.py`
checks health, the stub badge, a report and trace, planted claims and opposite
TLS verdicts. See [scripts/smoke_check.py](../scripts/smoke_check.py) and
[tests/test_container.py](../tests/test_container.py).

## Known limits

See [README.md, Limits](../README.md#limits) and [DEVPOST_STORY.md](../DEVPOST_STORY.md).

- The same author wrote the synthetic incidents, rules and answer key.
  Routing keywords and thresholds are tuned to these fixtures. Generated
  variants cannot establish reliability on real outages.
- Only the four causes in [app/causes.py](../app/causes.py) have rules.
  An unmodeled cause can be true and still fail. `cause_confirmed` means the
  rule passed, even if another explanation is possible.
- Exact citations can reject true claims. Metric comparisons allow relative
  tolerance. Shipped text uses observations, while JSON `facts` retains the
  draft values ([app/agents.py](../app/agents.py)).
- The published live comparison used one run per selected scenario, supplied
  the permitted causes and citations, and omitted the default OpenRouter
  model. It cannot rank models or estimate error rates. The harness allows
  longer calls than the app, and the later provider restrictions were tested
  with a fake OpenRouter ([README.md](../README.md#evaluate-live-models)).
- The public demo has a single host, shared capacity and public recent traces.
