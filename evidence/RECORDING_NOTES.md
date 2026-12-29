# Demo video — recording notes (Dec 5, 2026)

> **Historical record.** The video shows v1, before the judge workspace existed.
> These notes are kept as written. For v2 hosting, see
> [DEPLOYMENT.md](DEPLOYMENT.md).

**Artifact:** `demo/demo-video.mp4` — 179.0s (cap 180s), 1280×720,
H.264 + AAC narration, burned-in captions. Recorded with Playwright
driving headless Chromium against the app served locally
(`uvicorn app.server:app`), assembled with ffmpeg. All run footage is
the real system on the **live provider** (OpenRouter →
anthropic/claude-haiku-4.5); the incident runs visible on screen are
genuine runs from the recording session (their reports are in this
folder: `demo_inject_run_live.json`, `live_run_s10_rejection.json`,
`eval_results_live.md`).

**Status of this cut:** DEMO_SCRIPT.md plans the final recording for
Dec 6 against the live deployment. The deployment is still blocked
(Bolt B3 — GCP billing card), so this is the rehearsal cut recorded
against the local server, per the parent tasking. If the deployment
lands, re-record against it and restore the two withheld lines below;
if it does not, this cut is the submission video and every claim in it
is true of the local system it shows.

## Deviations from DEMO_SCRIPT.md — all deliberate, none hidden

1. **Local server, not the deployment.** Beats say "live deployment"
   in a few places; the footage is the same system served locally.
   Beat 6's closing line "It is deployed live — the link is in the
   submission. Open it, and run it yourself" is **withheld** —
   narration ends at "Every failure absorbed." — because no deployment
   exists yet and the line would be false.
2. **The shipped UI is a status page + JSON responses.** There is no
   step-by-step run view, side-by-side summary panel, or trace
   waterfall page. The video shows the real pages and the real report
   JSON exactly as the browser renders them — no mockups, no
   re-typeset results. Beat 2's hand-written summary is presented on a
   clearly labelled example page ("EXAMPLE — HAND-WRITTEN SUMMARY
   (NOT SYSTEM OUTPUT)"), with the raw alert (the system's real
   BASE_ALERT) shown above it, as the beat requires.
3. **Beat 3's verifier sentence was adjusted.** Script: "…and it
   rejects this one, because no tool output supports it." In the
   recorded live run — as in the main-scenario live runs in the eval
   evidence — the draft's 10 claims were all evidence-cited and
   shipped (`claims_rejected: []`); Haiku does not draft the planted
   TLS claim on the full-window scenario. The narration therefore
   states the verifier's rule and its **measured** Breaker catch rate
   (10/10 injected false claims, E4) instead of narrating a rejection
   that is not on screen. A genuine live verifier rejection from this
   session is preserved in `live_run_s10_rejection.json` (partial-
   window variant: a root-cause claim rejected because the retry-storm
   evidence chain is incomplete in the restricted window).
4. **Beat 3's trace segment is spliced at the planned view change.**
   The in-recording navigation landed on a FastAPI health-check trace
   (the framework auto-instruments every HTTP request), so the trace
   shown is a genuine `incident.run` trace from the same system and
   session — spans: incident.run, agent.triage, agent.diagnose,
   tool.*, agent.draft, agent.verify, agent.report — recorded
   separately and cut in where the script changes views.
5. **Beat 4's injection was run via the system's own `--inject` flag**
   (the web UI exposes no injection control). The run was executed
   live in-session; the footage shows that run's actual report JSON,
   including its `degraded_mode` note (two tool failures absorbed by
   retry). Full report: `demo_inject_run_live.json`.
6. **Narration voice:** edge-tts was unreachable from this VM (proxy
   TLS/timeout failures, three attempts). Narration was synthesized
   locally with Piper (`en_US-amy-low`). Captions are burned in from
   the identical narration text.
7. **Beat 5 numbers** are the live suite's measured values
   (citation 1.0, completion 1.0, p95 9.97s), matching the on-screen
   published report — the LIVE variant, because every run shown was a
   live-provider run.

## Claim-by-claim reproduction (for B4's Breaker note)

Every claim the video makes reproduces on the local system:
run the server, click "Run the scripted incident" → the report on
screen (10 cited claims, timeline, postmortem); `/traces` → the
incident trace; `python -m app.run_once --inject` → the degraded-mode
recovery; the eval table is `evidence/eval_results_live.md` itself.
The one script claim NOT in the video is the deployment claim,
withheld per deviation 1 — it becomes reproducible only when B3 lands.
