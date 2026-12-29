# Upgrade plan: the model proposes, the evidence decides

Written Dec 29, 2026, before any of the work below. It starts from `5da3bd5`, the
head of [pull request #4](https://github.com/johnsonjr/zyrelyx-incident-agent/pull/4),
and replaces that pull request.

## What the research found

**In this repo**

- `_root_cause` in `app/agents.py` rejects a certificate expiry, a database crash
  and a traffic surge by name, without reading the evidence. That contradicts the
  thesis: for those three, the evidence does not decide.
- There is one incident. The same claim has never been judged on two sets of evidence.
- The stub returns a fixed list of twelve claims, three of them false. It ignores
  its prompt, so a false alarm gets the full outage story, and so does a run whose
  live model failed and fell back to the stub.
- A model reply that cannot be parsed is billed, but its tokens and cost are
  dropped, so a report can show less than was spent.
- One test could not fail for the right reason. In
  `test_suite_fails_when_the_verifier_mishandles_a_false_claim`, the sabotaged
  verifier takes two arguments and the pipeline passes three. The suite failed
  because every run crashed, not because the sabotage was caught.
- The draft prompt says to cite evidence but never says which sources each kind of
  claim needs, although the verifier requires an exact match.

**In [pull request #2](https://github.com/johnsonjr/zyrelyx-incident-agent/pull/2)**,
a closed parallel rebuild

- Its INC-002, where the certificate really expired, is the right idea. So are its
  breaker checks: change one fact in every true claim, and judge one claim on both
  incidents. These are ported, not merged.
- Its INC-002 reuses the latency series of INC-001, which starts climbing at 02:08.
  The certificate expires at 02:11:30. The symptom came before the cause, so the
  incident needs its own series.

**On OpenRouter**, from its API reference and public price list

- Every reply reports the amount charged, in `usage.cost`.
- `provider.max_price` limits a request to providers at or below a given price. With
  a token limit, that makes the worst case of a call computable before it is sent.
- A call that times out on our side may still be billed, so its reserved cost has to
  stay counted.
- `anthropic/claude-haiku-4.5` costs $1 per million input tokens and $5 per million
  output tokens. v1's live runs used about 8,600 and 1,450 tokens each.

## Design

### 1. Causes are decided by evidence

One rule per cause, in one new module. A rule is an ordered list of typed checks.
Each check records what the claim needs, what was observed, whether it holds and the
records that decided it. The verifier, the evidence view and the counterfactual notes
all read the same checks, so they cannot disagree.

| Cause | Must cite exactly | Ships only if |
|---|---|---|
| Certificate expiry | `logs:payments-api` | The certificate had expired by the first error, and that error is a failed handshake with it |
| Database crash | `metrics:pool` | Database readings stop for 2 minutes or more, connections drop to 0 with them, and no queue came first |
| Traffic surge | `metrics:http`, `metrics:clients` | Requests reach 1.5 times normal by the time latency or errors pass their limits, and retries explain less than half of the increase |
| Retry storm | deploys, checkout logs, clients, pool | Deploy, then no backoff, then over 1,000 retries a minute, then a full pool, in that order |

- A rejected cause names the checks that failed, the smallest change to the evidence
  that would satisfy them, and the cause this run does support, if any. Both are
  offered only after the verifier has accepted them.
- INC-002 is INC-001's twin: the same alert, but the certificate expires. INC-003 (the
  database goes down) and INC-004 (traffic really surges) follow, so that each cause is
  true somewhere and the same four claims can be judged on all four incidents.
- The incident is chosen next to the alert, never inside it. The drafter must not see
  an id such as `tls-expiry`.
- A new page, "Same claim, different evidence", runs the verifier on every pair and
  shows the certificate claim on both incidents side by side.

### 2. A stub that reads

- It gets the same prompt a model gets: the alert, the triage guess and the evidence.
  It drafts only from them, with rules that are simpler than the verifier's, so it can
  be wrong on partial evidence or a misleading alert.
- No planted claims in its draft. False claims are added only when someone asks for
  them, and are labeled as injected.
- On healthy evidence it drafts a short summary of what was checked. That needs one new
  kind of claim: a metric stayed within its alert limit.
- Reports gain an outcome: cause confirmed, cause not confirmed, no incident or
  insufficient evidence.

### 3. A live evaluation with a hard cap

- `python -m eval.live_run` prints an estimate without a key, and spends nothing until
  it is told to run.
- Before each call it reserves the most that call can cost: prompt bytes as an upper
  bound on tokens, the output limit and the price cap. If spending plus the reserve
  would pass the budget, it stops and keeps what it has.
- A ledger on disk carries spending across restarts, so $1.00 is a total and not a
  limit per attempt.
- The model stays `anthropic/claude-haiku-4.5`, so that v2 can be compared with v1.
- The summary gives the reason for every rejection, and separates claims the evidence
  contradicts from true claims with an imperfect citation. Steps that fell back to the
  stub are marked and not counted as live.
- It is tested with mocked HTTP only. It has not been run: that needs a key, which this
  build does not have.

### 4. Checks and words

- Expectations for the new scenarios are registered in `scenarios/v3/` before the code
  that has to meet them. v1 and v2 files do not change.
- The answer key gets worlds where each cause is true and near misses where it is not,
  such as a certificate that expired after the errors began. A verifier that accepts or
  rejects any cause by name must fail it.
- The breaker changes one fact at a time in every true claim, and judges the same
  claims on every incident.
- README, story, demo script and workspace lead with the thesis, show the contrast and
  state the limits.

## How this maps to the rubric

| Criterion | Weight | What changes |
|---|---|---|
| R1 Architecture and engineering | 35% | One typed rule per cause shared by three consumers, evidence-driven drafting, spend control, a stronger answer key |
| R2 Innovation | 25% | The same claim gets a different verdict on different evidence, and each rejection comes with a checked way to flip it |
| R3 Utility and scalability | 25% | Four incidents instead of one, a no-incident report for false alarms, a priced live evaluation |
| R4 Execution and clarity | 15% | The contrast page, clearer scenario labels, no planted claims unless asked for |

## Risks

| Risk | Answer |
|---|---|
| A new rule ships a false cause | Near-miss worlds for every check, one-fact mutants and a four-by-four matrix |
| The rules are tuned to four made-up incidents | True, and stated in the limits. The answer key varies them, but they stay synthetic |
| Published counts change | Expected, because the stub stops planting claims. Every changed number is listed in the pull request |
| The video script goes stale | The pull request lists the new labels and the scenes that change |
| The live run goes badly | It gets published as it is |

## Cut on purpose

- A connector to a real monitoring system.
- More model steps. Two can use a model, triage and drafting, and the docs say so.
- Relaxing the exact-citation rule. The prompt now states the rule instead.
- New dependencies.

## Before, measured on `5da3bd5`

508 tests pass. Suite v2 passes 10 of 10 and v1 passes 9 of 10. The breaker catches
10 of 10. The answer key ships 0 of 4,780 false claims and all 1,520 true ones. A plain
core-outage run ships 9 claims and rejects 3, and a false alarm ships 1 and rejects 11.
