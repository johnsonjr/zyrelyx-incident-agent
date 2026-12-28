# DEMO_SCRIPT — Verified Incident Response

> **Written for v1.** The beats still apply, but v2 has an interactive workspace
> at `/`. Film Beats 2 to 4 there: run `INC-001`, follow the TLS claim's link to
> `INC-002`, then run `s02` for the tool failure. The Beat 5 numbers are v1
> live-model results and do not describe v2.

**Video:** ≤180 seconds, screen recording of the live system only (no slides except Beat 1–2 title cards)
**Storyboard source:** `DEMO_STORY.md` — 6 beats, mapped 1:1 below
**Recording target:** A current build running locally or on a verified deployment
**Total runtime:** 3:00 exactly — do not overrun

> **Honesty rules for this recording — read before filming**
> - Synthetic telemetry is labelled **"synthetic telemetry"** on screen whenever it appears, and the narration says the words "synthetic telemetry" out loud the first time it is shown in each beat where it appears.
> - The Dec 5 recording covers the pre-remediation build; published OpenRouter evaluations exist for both the pre-remediation and the remediated build. For a new recording, use the actual provider and environment on screen and identify published measurements by build.
> - Every number spoken in Beat 5 is a measured number from the published eval report, inserted via the placeholders below. If a number fails its pre-registered threshold, say the measured number anyway — pass or fail.
> - If it is on screen, it must reproduce on the live deployment. No mocked-up screens, no pre-baked results.

## Placeholders — fill after the eval suite runs

| Placeholder | Meaning | Source | Pre-registered threshold |
|---|---|---|---|
| `1.0` | Report claim-citation rate — claims citing a tool-output ID / total claims (E1) | Evaluator's 10-scenario fallback suite report in `EVIDENCE/` | 1.0 |
| `1.0` | End-to-end completion rate — incidents completing with zero manual steps / scenarios run (E2) | Same suite run as E1 | 0.95 |
| `6.7` | Incident run latency, p95 wall-clock per incident, in seconds | Latency table measured during the suite run (remediated build, live route) | 300s |

**Instruction to editor:** The values above are the remediated build's published measurements. If the suite is re-run, search this file for `1.0`, `1.0`, and `6.7` and replace every occurrence with the measured value exactly as published in the new eval report. Do not round up, do not paraphrase, and do not record Beat 5 until the replacements are done.

## How to read this script

- **ON SCREEN** = exactly what the viewer sees, including every click and keystroke, in order. Do the actions in the order written — the narration is timed to them.
- **NARRATION (word-for-word)** = read verbatim. Do not improvise numbers, model names, or capability claims.
- **DIRECTOR NOTE** = timing / honesty check for that beat. Not spoken.

---

## Beat 1 — Hook

**Timestamp:** 0:00–0:15 (15 seconds)
**Storyboard beat:** 1. Hook

### On screen

1. Black title card, white text, centred: `Verified Incident Response`
2. Second line fades in underneath: `A verification-first multi-agent on-call copilot`
3. No clicks, no typing. Hold the card for the full beat.
4. At 0:13, begin a slow fade toward the live deployment — the fade completes as Beat 2 starts.

### Narration (word-for-word)

> "An incident alert fires at two a.m. The first thirty minutes of most incidents are spent gathering evidence — and writing a summary nobody can fully trust. Watch an agent team do it in minutes, and prove every line."

### Director note

- ~38 words in 15 seconds — brisk but deliberate. Start speaking at 0:01, finish by 0:14.
- Title cards are the only non-system visuals allowed in the whole video, and only in Beats 1–2.

---

## Beat 2 — Problem

**Timestamp:** 0:15–0:40 (25 seconds)
**Storyboard beat:** 2. Problem — raw alert + a hand-written summary with one plausible-but-wrong claim

### On screen

1. **0:15 —** Cut to the live deployment in the browser. The demo service status page is open.
2. **0:17 — Click** the "Trigger demo alert" control (or run the prepared trigger, if the deployment exposes the alert via its demo panel — use whichever control the live deployment actually ships; do not simulate the click).
3. **0:19 —** The raw alert appears on screen. The on-screen banner reading **"synthetic telemetry"** must be visible in frame. **Scroll** slowly so the alert fields are readable: service name, severity, error signal, and timestamp.
4. **0:27 — Click** to open the side-by-side panel showing the example hand-written incident summary.
5. **0:30 — Move the cursor** to the highlighted sentence in that summary — the one plausible-but-wrong claim — and **hover** on it for the rest of the beat. Do not click it.
6. Hold. No typing in this beat.

### Narration (word-for-word)

> "This is the raw alert from our demo service — synthetic telemetry, labelled as synthetic on screen. And this is what unverified drafting ships: a hand-written summary with one claim that sounds right, reads confidently — and is not supported by any evidence underneath it. In a real incident, that is the line that sends the team in the wrong direction."

### Director note

- The words "synthetic telemetry" are spoken at ~0:20, while the labelled alert is in frame. This is a required honesty label, not ad-lib — do not drop it.
- The hand-written summary is an *example of the problem*, not system output. Keep the cursor hover, not a click, so it never looks like the system produced it.

---

## Beat 3 — Live demo: the run

**Timestamp:** 0:40–2:00 (80 seconds)
**Storyboard beat:** 3. Live demo — the run: alert → triage → diagnostic tool calls → draft with claim→citation mapping → verifier rejects the unsupported claim → verified timeline + postmortem

### On screen

1. **0:40 — Click** back to the live run view for the alert fired in Beat 2. The run starts from the real alert — do not re-trigger or restart it off-camera.
2. **0:44 —** The triage step appears. **Scroll** just enough to keep the triage classification (severity, affected service, incident type) centred in frame.
3. **0:55 —** The diagnostic step runs. Tool calls appear one by one — logs, metrics, and health checks against the demo service. **Do not click anything** while the calls run; let each call's real output land on screen. If the outputs scroll, **scroll down slowly** to follow them so each tool-output ID stays readable.
4. **1:15 —** The draft report assembles. Each claim in the draft is shown next to its citation — the tool-output ID it claims to rest on. **Move the cursor** down the claim→citation list, pausing briefly on two or three mappings.
5. **1:30 —** The verifier step runs. **Stop scrolling. Hold the frame still.**
6. **1:35 —** The verifier **rejects the unsupported claim on camera**. The rejected claim must be visibly struck, flagged, or removed, with its rejection reason readable. **Move the cursor** to the rejection and **hover** until the narration names it.
7. **1:45 — Click** to open the final verified output: the verified incident timeline and the postmortem draft. **Scroll** slowly from the top of the timeline to the top of the postmortem draft.
8. **1:55 — Click** to the OpenTelemetry trace view for this same run. One trace, one span per agent step. **Hover** across the spans left to right and hold until the beat ends.

### Narration (word-for-word)

> "Now the same alert, live. The agents take it from here. First, the triage agent classifies it — severity, service, and incident type. Next, the diagnostic agents run real tool calls — logs, metrics, and health checks against the demo service — working from synthetic telemetry, and every call returns evidence with its own ID. The draft report then assembles claim by claim, and each claim is mapped to the tool output it rests on. Watch this step. The verifier checks every claim against the evidence — and it rejects this one, because no tool output supports it. The verifier checks the cited outputs and renders the supported facts. The timeline and postmortem use those same verified findings, with suggested actions labeled separately. And here is the same run as an OpenTelemetry trace — every agent step is a span you can inspect."

### Director note

- This is one continuous live run. No cuts inside 0:40–2:00 except the planned view changes (run view → verified output → trace view). If the run stalls or errors mid-take, stop and re-record the whole beat — do not edit around it.
- "Synthetic telemetry" is spoken again at ~1:05 while diagnostic outputs are in frame.
- Narration says "the agents" throughout the run beats. One model-naming rule applies to the whole script: no narration line names a model or claims live LLM inference — the single exception is Beat 5's final sentence, which names the model only when the recorded run actually used the live provider (the LIVE variant). For a stub recording, the STUB variant is read and no model is named anywhere.
- The verifier rejection (~1:35) is the centrepiece of the video. If it is not clearly readable on screen, the take fails — re-record.
- The workspace shows rejected claims beside published ones, each with its cited evidence. Film this beat on the TLS card.

---

## Beat 4 — Live demo: the failure

**Timestamp:** 2:00–2:30 (30 seconds)
**Storyboard beat:** 4. Live demo — the failure: inject a downstream failure + rate limit live; the run absorbs it and completes with a degraded-mode note

### On screen

1. **2:00 —** Start a fresh run from the run view. **Click** "New run" (or the live deployment's equivalent control) and trigger the demo alert again the same way as Beat 2. The **"synthetic telemetry"** label must again be visible in frame.
2. **2:06 — Click** the failure-injection control in the demo panel: inject downstream failure + rate limit. Both injections must be visibly armed on screen before the run reaches the diagnostic step.
3. **2:10 —** Let the run proceed without intervening. The failure surfaces on screen — a failed or rate-limited tool call, followed by the retry / fallback behaviour. **Do not click, refresh, or help it along.**
4. **2:22 —** The run completes. **Scroll** to the degraded-mode note in the final output and **hover** on it.
5. Hold on the completed, degraded-mode output until the beat ends.

### Narration (word-for-word)

> "Now we break it — on purpose, live. We inject a downstream failure and a rate limit into this run, on synthetic telemetry. The run does not hide it. It retries, falls back, and still completes — with a degraded-mode note in the output saying exactly what was affected. Error handling, shown — not claimed."

### Director note

- Zero manual steps during the recovery (2:10–2:22). Any click that helps the run recover invalidates the take — this beat is the error-handling evidence.
- If the run does *not* complete, keep the footage decision for the team: re-record, and report the failure honestly in testing. Do not fake a completion.

---

## Beat 5 — Result

**Timestamp:** 2:30–2:50 (20 seconds)
**Storyboard beat:** 5. Result — the measured eval numbers, read from the published report on screen

### On screen

1. **2:30 — Click** to open the published eval report for the scenario suite (the report file / page in `EVIDENCE/`, as published with the submission).
2. **2:33 — Scroll** to the results table. The three numbers in the narration must be visible in frame at the moment they are spoken: claim-citation rate, end-to-end completion rate, and p95 latency.
3. **2:40 — Move the cursor** to the claim-citation rate, then to the completion rate, then to the latency figure, in narration order.
4. No typing. Hold on the results table until the beat ends.

### Narration (word-for-word)

> LIVE variant: "These are the measured results, from the published eval report on screen — not estimates. Across the scenario suite, the claim-citation rate was 1.0. The end-to-end completion rate was 1.0. And p95 latency per incident run was 6.7 seconds. Measured against the live system — the agents run on Claude Haiku 4.5."
> STUB variant (only if recorded against the stub): "…Measured against the deterministic stub provider the system currently runs on."

### Director note

- **Do not record this beat until `1.0`, `1.0`, and `6.7` have been checked against the current published eval report** (and replaced if the suite was re-run). Read them exactly as published.
- Report pass or fail against the pre-registered thresholds (E1: 1.0 · E2: 0.95 · latency p95: 300s). A failing number is spoken as measured — never rounded up, never omitted.
- The final sentence must match the provider the recorded run actually used (LIVE or STUB variant above). Do not claim live LLM inference for a stub run, and do not hide a live run behind stub wording. This is the same model-naming rule stated in Beat 3 and the pre-recording checklist — it is the only place a model may be named.
- Method precision (per the s05 root-cause note in `EVIDENCE/`): the suite ran configured for the live provider, but the unknown-service scenario (s05) returns early with no LLM calls and fails as registered. Do not describe the suite — in narration or in answer to a judge's question — as every scenario exercising live inference.

---

## Beat 6 — Close

**Timestamp:** 2:50–3:00 (10 seconds)
**Storyboard beat:** 6. Close

### On screen

1. **2:50 — Click** back to the verified incident timeline from Beat 3 — the finished, fully cited output.
2. **2:54 — Scroll** once, slowly, to the end of the timeline so the last citation is visible.
3. **2:57 —** Fade to black. End card text, white on black: `Verified Incident Response — every claim cited.`
4. Recording ends at exactly 3:00.

### Narration (word-for-word)

> "The repository contains the code, evidence, and steps to run this demo."

### Director note

- ~21 words in 10 seconds. Finish speaking by 2:58 so the end card lands in silence.
- If a hosted link is included, verify the endpoint and complete an incident run before recording.

---

## Pre-recording checklist

- [ ] `1.0`, `1.0`, `6.7` checked everywhere in this script against the current published eval report (remediated build)
- [ ] Live deployment URL opens, and one full rehearsal run completes end-to-end
- [ ] "Synthetic telemetry" label visible in frame in Beats 2, 3, and 4
- [ ] Verifier rejection in Beat 3 is readable at normal playback speed
- [ ] Failure injection in Beat 4 completes with a visible degraded-mode note, with zero manual help
- [ ] Eval report (Beat 5) is the published report, and the three numbers on screen match the narration
- [ ] No narration line names a model or claims live LLM inference — except Beat 5's final sentence (LIVE variant), read only when the recorded run used the live provider; otherwise the STUB variant is read and no model is named anywhere
- [ ] Total runtime checked at ≤3:00
