# Verified Incident Response — a verification-first multi-agent on-call copilot

## The catch

Mid-incident, the draft report states, confidently: **"The TLS certificate expired."** It sounds right. It is the kind of line that ends up in postmortems and sends a team chasing certificates for an hour.

It is also false — and in this system it never ships. The verifier checks the claim against the tool evidence and finds exactly one TLS line in the logs: a warning that the certificate *expires in 29 days*. No expiry event exists. The claim is rejected, on the record, with the citation trail showing why — and the report that ships contains only what the evidence supports: a retry storm from a bad deploy saturating the payments database pool.

Then run the twin incident, where the certificate really did expire. The same claim, word for word, now ships. The verifier is not matching a list of bad answers. It is reading the evidence.

That gate is the product. Everything below is how it works.

## The problem

An incident alert fires at 2 a.m. The first 30 minutes of most incidents are not spent fixing anything — they are spent gathering evidence: pulling logs, checking metrics, confirming which service is actually unhealthy, and reconstructing what happened in what order.

Then someone has to write it up. Under time pressure, that summary is drafted fast, from memory and fragments — and it can contain claims that sound plausible, read confidently, and are not supported by any evidence underneath them. One wrong claim in an incident summary can send the response team in the wrong direction, mislead stakeholders, and quietly become the "official" record in the postmortem.

The core problem is not drafting speed. It is **trust**: a normal incident report gives the reader no way to tell which lines are evidence and which lines are inference, guesswork, or outright fabrication.

Verified Incident Response is built around a simple rule that fixes that: **no claim ships without a citation.**

## How it works

An alert goes in one end; a verified incident timeline and a postmortem draft come out the other — with every claim in between checked against tool evidence before it is allowed to ship.

1. **Alert** — An incident alert fires from the demo service. The demo runs on synthetic telemetry, labelled as synthetic wherever it appears.
2. **Triage** — The triage agent classifies the alert: severity, affected service, and incident type. That classification decides which telemetry is read first.
3. **Diagnostic tool calls** — A router reads the sources triage points at, then follows leads in the evidence: a retry spike sends it to the upstream service, a quiet one does not. Every call records why it was made. Every tool call returns evidence with its own tool-output ID. Nothing in the later report is allowed to rest on anything else.
4. **Draft with claim→citation mapping** — A draft incident report is assembled claim by claim. Each claim is explicitly mapped to the tool-output ID (or IDs) it rests on. A claim with no mapping is not a claim yet — it is a liability, and it is treated that way.
5. **Verification — unsupported claims are rejected** — A dedicated verifier agent checks every claim in the draft against the cited tool evidence. If the evidence does not support the claim, the verifier rejects it and it is removed before the report ships, and the record shows what was needed, what the citation actually says, and the smallest correction that would have passed. This is not a style pass or a second draft — it is a gate, and the gate can say no.
6. **Verified timeline + postmortem** — What survives verification becomes the output: a verified incident timeline and a postmortem draft rendered from checked facts and the supporting outputs cited by each claim. Suggested actions are labeled separately.

Every agent step in the run is emitted as an OpenTelemetry span, so the full run — triage, each tool call, drafting, and each verifier decision — can be inspected as a single trace after the fact.

The system is also built to absorb failure, not just the happy path. When a downstream tool call fails during a run, the run retries, absorbs the failure, completes, and records a degraded-mode note in the output stating what was affected — shown live in the demo video, not just described here.

## What makes it different

Most agent demos optimise for fluency: a confident, well-written answer, fast. This system optimises for the opposite property — **verifiability** — and treats fluency without evidence as a defect.

- **Verification-first, by architecture.** Verification is not a prompt instruction ("please be accurate") and not a human review step after the fact. It is a separate agent with a separate job — checking claim→citation mappings against tool outputs — and the authority to reject claims before anything ships.
- **Citations are structural, not decorative.** A claim does not get a citation because it sounds finished; it only survives if its citation resolves to a real tool output that supports it. Uncited and unsupported claims are removed by the system itself.
- **Built so its own reports cannot contain uncited claims.** Fabricating demo results or metrics is a disqualifying offence at this event — and rightly so. This system takes that standard and applies it to itself: its incident reports are constructed so that a claim with no evidence behind it cannot make it into the shipped output. The verifier is the mechanism; the claim→citation map is the audit trail.
- **Failure is demonstrated, not asserted.** Error handling is shown in the demo by injecting a downstream failure and a rate limit into a run and letting it recover with a degraded-mode note — evidence a judge can watch and reproduce on the system itself, rather than a bullet point to take on faith.
- **Everything is inspectable.** The source code, the OpenTelemetry traces, the published eval report, and the demo video are all part of the submission — and one command, `docker compose up --build --wait`, runs the whole thing on your machine with no keys.

## Measured results

### This build (v2), deterministic stub

These runs make no model calls. They measure the verifier and the pipeline, not a live model.

- **Registered scenarios:** 10 of 10 pass.
- **Planted false claims:** 10 of 10 rejected.
- **Mutation:** every supported claim was corrupted one field or citation at a time. All 225 mutants were rejected.
- **Counterfactual control:** the same TLS claim is rejected in the incident without an expiry and published in the one with it.

### Previous build (v1), including live-model runs

v2 changed the triage prompt and the routing, and has not been measured with a live model. The results below are v1's.

- **Claim injection: 10/10 caught.** Ten planted false claims — the TLS expiry, a database crash that never happened, a traffic surge that was one client's retries, a fabricated citation, a wrong number — were injected into drafts. The verifier rejected all ten.
- **Failure injection: absorbed.** Downstream tool calls were made to fail mid-run (HTTP 429 and 500). The run retried, completed, and recorded a degraded-mode note stating what was affected.
- **The gate bites on real output, not just planted claims.** On live runs against the real model, the verifier rejected 1–3 drafted claims in every scenario that reaches drafting (the unknown-service scenario stops before drafting, by design) — while the citation and citation-support rates of what shipped stayed at 1.0.

Measured with the project's scenario eval suite (the 10-scenario fallback set, run against the remediated v1 build on its live LLM route, Claude Haiku 4.5 via OpenRouter, on Dec 5, 2026), auditing every shipped report. Thresholds were pre-registered before the build's test phase and were not edited for v1. One scenario (s05, unknown-service handling) fails on a pre-registered expectation mismatch — its root-cause note is published in the repo evidence, and the 0.9 scenario pass rate it produces is reported as measured, at its ≥0.90 threshold. The unknown-service scenario stops before inference.

| Metric | Measured result | Pre-registered threshold |
|---|---|---|
| Claim-citation rate — claims citing a tool-output ID / total claims (E1) | 1.0 | 1.0 |
| Claim-citation support rate — shipped claims independently re-verified against replayed fixture evidence (E1 support) | 1.0 | 1.0 |
| End-to-end completion rate — incidents completing with zero manual steps / scenarios run (E2) | 1.0 | 0.95 |
| Scenario pass rate — scenarios passing all checks / scenarios run (E5) | 0.9 | 0.90 |
| Incident run latency — p95 wall-clock per incident, seconds (E6) | 6.7 | 300s |

Prior measurement, same suite, same day: the pre-remediation build recorded claim-citation rate 1.0, completion rate 1.0, scenario pass rate 0.9, and p95 latency 9.97s on the live route, and identical rates against the deterministic stub provider used in tests (p95 0.1s). After the remediation landed, the suite was re-run live against the remediated build — the table above is that run (full report: `evidence/eval_results_live_remediated.md`); its breaker pass (failure injection absorbed by retry, claim injection caught 10/10) is in `evidence/breaker_results_remediated.md`. Hosted behavior was verified on the v1 deployment on Dec 5, 2026 (record: `evidence/DEPLOYMENT.md`). That deployment is no longer up.

The full measured report is published with the submission evidence. Numbers are reported as measured, pass or fail.

## How this entry was built

The first build passed its own evals — and then an independent QA pass (separate agents, plus a Codex audit of the published repo) wrote a defect log against it: wording that outran evidence, a verifier metric that could pass vacuously, a breaker that always exited 0. Those defects were fixed in a remediation pass — stricter citation-support verification, 17 added adversarial and reliability tests — and the whole suite was then **re-measured live** against the remediated build: p95 latency improved from 9.97s to 6.7s, and the failing scenario (s05) still failed, published as-is. For v2 its expectation was re-registered, with the reason on record in `evidence/s05_root_cause.md`. The defect log, the QA reports, and both measurement rounds are in the repo, not summarised away.

Total inference spend for the v1 build, all its eval runs, and all its measurement: **$0.40 of the pre-registered $25 cap**, logged in the project's harness and reconciled in `evidence/COST_LEDGER.md`.

## Built with

- **python** — agent orchestration, tool layer, and the verifier
- **fastapi** — the API and the interactive workspace
- **sqlite** — durable traces and shared run limits
- **docker** — one-command local hosting
- **opentelemetry** — a trace span for every agent step, so each run is fully inspectable

## Links

- **Source code:** https://github.com/johnsonjr/zyrelyx-incident-agent
- **Demo video:** in the repo at `demo/demo-video.mp4` (179s, narrated;
  recorded against the first v1 build on the live LLM route — see
  `evidence/RECORDING_NOTES.md` for exactly how it was made and what
  was adjusted, and the submission's video field for the hosted link)
- **Run it locally:** `docker compose up --build --wait`, then open http://localhost:8080

## Disclosure

Version 1 of the code, prompts and agent logic was developed during the Dec 1–7, 2026 sprint window. Version 2 was developed on Dec 28, 2026. Third-party libraries/APIs credited in the repo THIRD_PARTY.md.
