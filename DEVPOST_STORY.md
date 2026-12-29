# Verified Incident Response — a verification-first multi-agent on-call copilot

**Try it live, no login: https://zyrelyx-demo.tailfd8ca3.ts.net**

## The catch

Mid-incident, the draft report states, confidently: **"The outage was caused by the payments-db TLS certificate expiring."** It sounds right. It is the kind of line that ends up in postmortems and sends a team chasing certificates for an hour.

It is also false — and in this system it never ships. The verifier checks the claim against the tool evidence and finds exactly one TLS line in the logs: a warning that the certificate *expires in 29 days*. No expiry event exists. The claim is rejected, on the record, with the citation trail showing why and a note saying what would have to be true for it to ship — and the report that ships contains only what the evidence supports: a retry storm from a bad deploy saturating the payments database pool.

That rejection is the product. Everything below is how it works.

**What you are looking at:** the public demo runs a deterministic stub, not a live model, over synthetic telemetry. The stub always drafts the same twelve claims, and we planted the certificate claim among them, with two other false causes, so you can watch a rejection on every run. In v1's recorded live-model run with the full evidence, the model did not draft that claim.

## The problem

An incident alert fires at 2 a.m. The first 30 minutes of most incidents are not spent fixing anything — they are spent gathering evidence: pulling logs, checking metrics, confirming which service is actually unhealthy, and reconstructing what happened in what order.

Then someone has to write it up. Under time pressure, that summary is drafted fast, from memory and fragments — and it can contain claims that sound plausible, read confidently, and are not supported by any evidence underneath them. One wrong claim in an incident summary can send the response team in the wrong direction, mislead stakeholders, and quietly become the "official" record in the postmortem.

The core problem is not drafting speed. It is **trust**: a normal incident report gives the reader no way to tell which lines are evidence and which lines are inference, guesswork, or outright fabrication.

Verified Incident Response is built around a simple rule that fixes that: **no claim ships without a citation.**

## How it works

An alert goes in one end; a verified incident timeline and a postmortem draft come out the other — with every claim in between checked against tool evidence before it is allowed to ship.

1. **Alert** — An incident alert fires from the demo service. The demo runs on synthetic telemetry, labelled as synthetic wherever it appears.
2. **Triage** — The triage agent classifies the alert: severity, affected service, and incident type. That classification scopes everything that follows.
3. **Adaptive diagnostic tool calls** — The alert decides which two or three tools run first, over the synthetic logs, metrics, health checks and deploy events. What they return decides which others run, and every skipped tool is listed with the reason. Each result carries its own tool-output ID. Nothing in the later report is allowed to rest on anything else.
4. **Draft with claim→citation mapping** — A draft incident report is assembled claim by claim. Each claim is explicitly mapped to the tool-output ID (or IDs) it rests on. A claim with no mapping is not a claim yet — it is a liability, and it is treated that way.
5. **Verification — unsupported claims are rejected** — A dedicated verifier, which is deterministic code and not a model, checks every claim in the draft against the cited tool evidence. If the evidence does not support the claim, the verifier rejects it and it is removed before the report ships. Each rejection comes with a counterfactual note saying what would have to be true for the claim to ship: the exact value, log line or source, or a plain statement that the verifier has no check that could confirm it. A corrected claim is suggested only if the verifier has already accepted it. This is not a style pass or a second draft — it is a gate, and the gate can say no.
6. **Verified timeline + postmortem** — What survives verification becomes the output: a verified incident timeline and a postmortem draft rendered from checked facts and the supporting outputs cited by each claim. Suggested actions are labeled separately.

Two steps can use a model: triage and drafting. Tool routing, verification and the report are deterministic code, so a model can propose a claim but never approve one.

Every agent step in the run is emitted as an OpenTelemetry span, so the full run — triage, each tool call, drafting, and each verifier decision — can be inspected as a single trace after the fact.

The system is also built to absorb failure, not just the happy path. When a downstream tool call fails during a run, the run retries, absorbs the failure, completes, and records a degraded-mode note in the output stating what was affected. Judges can trigger this themselves with the "Tool failure" incident in the workspace.

## What makes it different

Most agent demos optimise for fluency: a confident, well-written answer, fast. This system optimises for the opposite property — **verifiability** — and treats fluency without evidence as a defect.

- **Verification-first, by architecture.** Verification is not a prompt instruction ("please be accurate") and not a human review step after the fact. It is a separate, deterministic stage with one job — checking each claim's values and citations against tool outputs — and the authority to reject claims before anything ships.
- **Citations are structural, not decorative.** A claim does not get a citation because it sounds finished; it only survives if its citation resolves to a real tool output that supports it. Uncited and unsupported claims are removed by the system itself.
- **Built so its own reports cannot contain uncited claims.** Fabricating demo results or metrics is a disqualifying offence at this event — and rightly so. This system takes that standard and applies it to itself: its incident reports are constructed so that a claim with no evidence behind it cannot make it into the shipped output. The verifier is the mechanism; the claim→citation map is the audit trail.
- **Judges can attack it.** The workspace lets anyone write their own false claim and compare each claimed value with the observed one, beside the evidence that decided it. A claim gets no special treatment: true values ship, reworded from the evidence. The verifier compares values and does not read the sentence, so the page never calls your own wording supported.
- **Failure is demonstrated, not asserted.** Error handling is shown in the demo by injecting a downstream failure and a rate limit into a run and letting it recover with a degraded-mode note — evidence a judge can watch and reproduce on the system itself, rather than a bullet point to take on faith.
- **Everything is inspectable.** The source code, the OpenTelemetry traces, the published eval reports, and the demo video are all part of the submission — and one free command starts the whole system, so you can run it yourself.

## Measured results

There are two sets of measurements, and they are kept apart. **v2**, the current build, was measured only on the deterministic stub, at $0. **v1**, the first build, was also measured on a live model. v2 has not been run on a live model.

### v2, on the deterministic stub (Dec 29, 2026)

- **Verifier against an independent answer key:** 0 of 9,483 false claims shipped, 0 of 8,787 badly cited claims shipped, and 0 of 2,929 true, correctly cited claims were rejected. The key is computed from the raw records, without the verifier's own checks, over the four recorded incidents and 196 seeded variants, some with a broken causal chain. **The cost:** all 2,951 true claims that cited one source too many or too few were rejected, because the citation rule is exact.
- **Claim injection: 10/10 caught**, and every registered false claim added to the 10 eval scenarios was rejected for the expected reason. These ten were written by hand, and three of them name causes the verifier can never confirm, so the answer key above is the stronger test.
- **Scenario suites:** 10/10 pass with the corrected `s05` expectation (`--suite v2`). The original pre-registration (`--suite v1`) still gives 9/10, with `s05` failing as published.
- **Citation, citation-support and completion rates:** 1.0 in both suites.
- **Latency, in process:** p50 4.29 ms, p95 4.46 ms and max 12.61 ms over 100 core-outage runs with three false claims each. Runs that absorb two injected tool failures take 206.71 ms at p50, 210.10 ms at p95 and 210.67 ms at most over 50 runs, nearly all of it deliberate waiting before retries.

These times contain no model calls, so they measure the pipeline and verifier, not a live agent. Reports: `evidence/v2/`.

### What we have not shown

- **v2 on a live model.** We don't know how often the exact-citation rule would reject a real model's true claims.
- **Real telemetry.** There is one synthetic incident and its variants, and no connector to a real monitoring system.
- **More than one root cause.** The verifier can confirm the retry storm. A true certificate expiry would be rejected too, with a note saying that no check can confirm it.

### v1, on a live model (Dec 5, 2026)

The adversarial numbers first, because they are the point:

- **Claim injection: 10/10 caught.** Ten planted false claims — the TLS expiry, a database crash that never happened, a traffic surge that was one client's retries, a fabricated citation, a wrong number — were injected into drafts. The verifier rejected all ten.
- **Failure injection: absorbed.** Downstream tool calls were made to fail mid-run (HTTP 429 and 500). The run retried, completed, and recorded a degraded-mode note stating what was affected.
- **The gate acts on real output, not just planted claims.** On live runs against the real model, the verifier rejected 1–3 drafted claims in every scenario that reaches drafting (the unknown-service scenario stops before drafting, by design) — while the citation and citation-support rates of what shipped stayed at 1.0. The published report does not say why each one was rejected, so some may have been true claims with imperfect citations.

Measured with the project's scenario eval suite (the 10-scenario fallback set, run against the remediated v1 build on its live LLM route, Claude Haiku 4.5 via OpenRouter, on Dec 5, 2026), auditing every shipped report. Thresholds were pre-registered before the build's test phase and were not edited afterwards. One scenario (s05, unknown-service handling) fails on a pre-registered expectation mismatch — its root-cause note is published in the repo evidence, and the 0.9 scenario pass rate it produces is reported as measured, at its ≥0.90 threshold. The unknown-service scenario stops before inference.

| Metric | Measured result | Pre-registered threshold |
|---|---|---|
| Claim-citation rate — claims citing a tool-output ID / total claims (E1) | 1.0 | 1.0 |
| Claim-citation support rate — shipped claims re-checked by the same verifier against replayed fixture evidence (E1 support) | 1.0 | 1.0 |
| End-to-end completion rate — incidents completing with zero manual steps / scenarios run (E2) | 1.0 | 0.95 |
| Scenario pass rate — scenarios passing all checks / scenarios run (E5) | 0.9 | 0.90 |
| Incident run latency — p95 wall-clock per incident over the 10 scenarios, seconds (E6) | 6.7 | 300s |

E1 support re-uses the verifier, so it shows that verdicts repeat, not that they are right. v2's answer key exists to test the second.

Prior measurement, same suite, same day: the pre-remediation build recorded claim-citation rate 1.0, completion rate 1.0, scenario pass rate 0.9, and p95 latency 9.97s on the live route, and identical rates against the deterministic stub provider used in tests (p95 0.1s). After the remediation landed, the suite was re-run live against the remediated build — the table above is that run (full report: `evidence/eval_results_live_remediated.md`); its breaker pass (failure injection absorbed by retry, claim injection caught 10/10) is in `evidence/breaker_results_remediated.md`. v1 was also checked on a Google Cloud deployment that day, which has since been retired (record: `evidence/DEPLOYMENT.md`).

The full measured reports are published with the submission evidence. Numbers are reported as measured, pass or fail.

## How this entry was built

The first build passed its own evals — and then an independent QA pass (separate agents, plus a Codex audit of the published repo) wrote a defect log against it: wording that outran evidence, a verifier metric that could pass vacuously, a breaker that always exited 0. Those defects were fixed in a remediation pass — stricter citation-support verification, 17 added adversarial and reliability tests — and the whole suite was then **re-measured live** against the remediated build: p95 latency went from 9.97s to 6.7s, at least partly because the postmortem no longer uses a model call, and the failing scenario (s05) still fails, published as-is. The defect log, the QA reports, and both measurement rounds are in the repo, not summarised away.

**AI coding tools were used throughout.** Coding agents wrote much of the code and docs under JJ's direction, and Codex audited v1. `THIRD_PARTY.md` lists them.

**v2 was then rebuilt from v1 inside the same submission window.** It made the verifier fail closed on malformed claims, turned the demo into a judge workspace, replaced fixed tool calls with adaptive routing, and added the counterfactual notes. It also made traces and run limits survive restarts, packaged everything as one free container, and put the tests, evals and container behind CI. v1 is preserved on the branch `backup/submitted-v1-2026-12-05`.

Total model spend for both versions: **$0.40 of the pre-registered $25 cap**, all of it on v1, logged in the project's harness and reconciled in `evidence/COST_LEDGER.md`. v2 used only the free stub.

## Built with

- **python** — agent orchestration, tool layer, and the verifier
- **fastapi** — the judge workspace, JSON API and trace endpoints
- **opentelemetry** — a trace span for every agent step, so each run is fully inspectable
- **sqlite** — traces and run limits that survive restarts
- **docker** — one command to run it all, on ARM64 or AMD64

## Links

- **Live demo:** https://zyrelyx-demo.tailfd8ca3.ts.net. It needs no key, login or
  payment. It is this repo's container on one Mac, shared through a free tunnel,
  and stays up for judging through Jan 8, 2027. Setup: `docs/LOCAL_HOSTING.md`;
  what has been checked: `evidence/DEPLOYMENT.md`.
- **Source code:** https://github.com/johnsonjr/zyrelyx-incident-agent
- **Demo video:** in this submission's video field.
- **v1 recording, for history:** `demo/demo-video.mp4` in the repo (179s) shows
  the first version on a live model, not the current build. How it was made:
  `evidence/RECORDING_NOTES.md`.
- **Run it yourself:** `docker compose up --build`, then open
  http://127.0.0.1:8080. Press "Run the incident — inject a false claim" and watch
  the false TLS claim get rejected against its own citation.

## Disclosure

All core code, prompts and agent logic were developed within the official Dec 1–31, 2026 submission window. Third-party libraries, APIs, hosting, video tools and AI coding tools are credited in the repo's `THIRD_PARTY.md`.

## License

Apache License 2.0 (Apache-2.0). See `LICENSE` in the repo.
