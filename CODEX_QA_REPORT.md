# CODEX QA REPORT — Zyrelyx submission, published-GitHub-state audit

> **Historical record.** This audits v1 at commit `cf8c24b` and is kept as
> written. For the current build, see [the QA checkpoint](.qa/CHECKPOINT.md).

**Date:** Sat Dec 5, 2026 (~11:05 AM EST) · **Auditor:** Codex-driven QA lane (independent of the build swarm)
**Target:** the **published** repo — a fresh `gh repo clone` of `github.com/johnsonjr/zyrelyx-incident-agent`, HEAD **`cf8c24b`** ("QA should-fixes #6/#7…"), verified via `git rev-parse HEAD` = `cf8c24bffc010f2d8980d3b49d2cfb3e27a7b680`.
**Delta focus:** this pass audits the GitHub state judges will actually see. It does not repeat `QA_READINESS.md` (the local-copy audit); it verifies the published tree, confirms the QA text fixes landed in it, and covers one lane the earlier audit never checked (CI). Known external gaps from `QA_READINESS.md` (no live deployment yet, Devpost video field empty, form steps 3–5) are unchanged and out of scope here.
**Method:** all commands/tests run by this lane against the clone; Codex (`codex exec`, stdin closed per protocol) received file contents and command outputs in-prompt — its file-tool host is missing from this install, so it cannot read files itself. No existing file was modified; this report is the only addition.

## Verdict summary

| Lane | Verdict | One-line basis |
|---|---|---|
| A. Clone integrity & cold start | **PASS** | HEAD = cf8c24b; tree complete; clean install, 13/13 tests, pipeline + server run cold from the clone |
| B. Published-content audit (Codex-led) | **CONDITIONAL** | Every number in README/story matches the evidence exactly; residual issues are wording-level, all inside the internal DEMO_SCRIPT (see N1–N3) |
| C. CI sanity | **PASS** | Codex review PASS, and GitHub Actions itself ran the workflow on the cf8c24b push: **completed / success, 19s** |
| D. Secrets & hygiene (published tree + full history) | **PASS** | Full-history and tree scans clean; only hits are the pre-commit hook's own detection patterns |
| E. Submission-surface check | **PASS** (repo-internal) | Every file the package references exists in the published repo at the referenced path |

**Overall: CONDITIONAL** — the published repo is sound and self-consistent on every measured claim; the only new findings are three wording defects in the published DEMO_SCRIPT (an internal production doc, not judge-facing submission text), ranked below.

---

## Lane A — Clone integrity & cold start · PASS

- Clone HEAD verified: `cf8c24b`; 7 commits, all in-window (first commit Dec 5, 09:55 EST — provenance unchanged from the earlier audit).
- Tree complete (48 files): `demo/demo-video.mp4` present (5.9 MB), `evidence/` present (9 files incl. `RECORDING_NOTES.md`, `s05_root_cause.md`), `.github/workflows/ci.yml` present, `scenarios/s01–s10.json` all present.
- Cold start from the cloned README alone: `python3 -m venv .venv && pip install -r requirements.txt` clean on Python 3.12.3; `pytest` → **13 passed** in 0.32s.
- `python -m app.run_once` → exit 0; the verifier's rejections of the planted false claims (DB-crash, traffic-surge) appear in the output with evidence-based reasons.
- Server smoke (`uvicorn app.server:app`): `GET /` → 200; `POST /run` → full verified-report JSON (provider `stub`, keyless); `GET /traces` → real trace list. All as the README documents.

## Lane B — Published-content audit (Codex-led) · CONDITIONAL

Codex audited README.md + DEVPOST_STORY.md + DEMO_SCRIPT.md claim-by-claim against the published evidence summaries. **Codex's raw verdict was FAIL** — on an evidence-summaries-only basis. This lane then adjudicated each Codex finding against the published code and recording notes (which Codex cannot read). Result: every *measured number* in the published texts matches the evidence exactly (E1 1.0, E2 1.0, E5 0.9, p95 9.97s live / 0.1s stub, Breaker 10/10, s05 disclosed), and the material mechanism claims hold. The surviving findings are N1–N3 below.

**Adjudications of Codex findings that did NOT survive as defects:**
- *"Story claims a rate-limit recovery the evidence doesn't establish"* — **Supported.** `app/telemetry.py` (published) injects exactly HTTP 429 (rate limit) + HTTP 500 under `--inject`, and `evidence/RECORDING_NOTES.md` documents Beat 4's injection run live via that flag with retry recovery. Residual nit only: `evidence/breaker_results.md` doesn't name the failure codes in its summary text.
- *"Universal verifier wording exceeds the evidence"* / *"implementation claims unverifiable"* — the verifier gate is architectural, not statistical: this lane watched the clone's own run reject claims on screen (Lane A), and `/traces` returned real spans. Strictness notes, not defects.
- *"First 30 minutes of most incidents…" framing* — rhetorical problem framing, unmeasured; low severity, unchanged from the build's own drafts.

**Fixes from the earlier audit — verified PRESENT in the published tree:**
- cf8c24b #6: DEMO_SCRIPT.md now cites the *"Evaluator's 10-scenario fallback suite report"* (line 18) — no "≥20-scenario" wording remains.
- cf8c24b #7: DEVPOST_STORY.md failure paragraph now reads *"the run retries, absorbs the failure, completes…"* — no "falls back" overstatement.
- e36e9eb #5: the "Everything is inspectable" bullet no longer asserts a live deployment (*"…once the live deployment link lands in this submission, you can run it yourself"*), consistent with the Links section's "Live deployment: pending."

## Lane C — CI sanity · PASS

- Workflow as written: checkout → setup-python `"3.12"` → `pip install -r requirements.txt` → `pytest`. `requirements.txt` includes both `pytest` and `httpx`; test discovery, paths, and working directory all align; no test needs network or API keys (keyless stub fallback).
- **Definitive evidence:** GitHub Actions ran this workflow on the cf8c24b push and finished **completed / success in 19s** (`gh run list`, run 47538918289).
- Codex review verdict: PASS. Its notes, all low/informational: the trigger is push-only (no `pull_request` trigger); dependencies are unpinned, so a future runner resolves newer versions than the local run used; Python is pinned to 3.12 but not to a patch release; no cache configured (speed only).

## Lane D — Secrets & hygiene · PASS

- Secrets scan over the **full git history** of the clone (all revisions, patterns for Anthropic/OpenAI/AWS/GitHub keys, private-key blocks, hardcoded `api_key=` assignments): **clean**.
- Tree scan: the only pattern matches are inside `hooks/pre-commit` — the hook's own detection regexes, same as the earlier audit found.
- Hygiene: no tracked `.env`, `__pycache__`, `.pyc`, or venv files (`git ls-files` clean); `.gitignore` covers local artifacts.

## Lane E — Submission-surface check · PASS (repo-internal references)

Every path the submission package references was confirmed present in the published repo at the referenced path:
- `demo/demo-video.mp4` (README + story) ✔ · `evidence/RECORDING_NOTES.md` (README + story) ✔ · `evidence/` results files ✔ · `THIRD_PARTY.md` (story disclosure) ✔ · `deploy.sh` / `DEPLOY.md` (README + story) ✔
- Repo URL is consistent across README.md, DEVPOST_STORY.md, and DEVPOST_READINESS.md: `https://github.com/johnsonjr/zyrelyx-incident-agent` ✔
- External surfaces (hosted video link in the Devpost video field, live deployment URL) remain open per `QA_READINESS.md` blockers 1–2 — not repo defects and not re-litigated here.

---

## NEW findings vs QA_READINESS.md — ranked

1. **N1 (medium) — DEMO_SCRIPT.md Beat 6 narration asserts a live deployment in the present tense.** The published script's closing line reads *"It is deployed live — the link is in the submission. Open it, and run it yourself."* README and story both say the deployment is pending. The script is a production doc for the planned Dec 6 re-record, but as published text it contradicts the rest of the package — the same defect class as the story bullet fixed in e36e9eb, one file over. (Codex finding 2; the earlier audit flagged a different Beat 6 line, "Every failure absorbed.")
2. **N2 (medium) — DEMO_SCRIPT.md contradicts itself about naming the model.** Its LIVE-variant narration says *"…the agents run on Claude Haiku 4.5,"* while its own pre-flight checklist requires *"No narration line names a model or claims live LLM inference."* One of the two instructions must win before any re-record. (Codex finding 5; not in the earlier audit.)
3. **N3 (low) — "live LLM route" phrasing vs s05.** The story says the eval suite was *"run against the system on its live LLM route"*; the s05 root-cause note records that s05 returns early with **no LLM calls**. The suite was configured for the live provider, but not every scenario exercised it. A precision nit in an otherwise disclosed method. (Codex finding 6.)
4. **N4 (informational) — CI robustness notes.** Push-only trigger and unpinned dependencies (Codex pass 2). CI is green today — verified on GitHub's own runners — but a future dependency release could turn it red without any repo change.
5. **N5 (informational) — `evidence/breaker_results.md` doesn't name the injected failure codes.** The 429/500 detail lives in code (`app/telemetry.py`) and `eval/breaker.py` comments, not in the evidence summary a judge reads first.

## Codex accounting

- **Ran:** `codex-cli 0.164.0-alpha.9` (`/opt/hatch-image/bin/codex`), model **gpt-6.1-terra**, read-only sandbox, JJ-authorized. Both passes used `codex exec … < /dev/null` (stdin closed — the known hang workaround) and completed normally: Pass 1 (published-content audit, ~32s) and Pass 2 (CI review, ~18s, 1,909 tokens).
- **Produced by Codex:** Pass 1 — verdict FAIL with 8 ranked findings (3 survive adjudication as N1–N3; the rest adjudicated above with reasons). Pass 2 — verdict PASS with 5 ranked findings (incorporated in Lane C).
- **Could not do:** read files or run commands — the install's file-tool host (`codex-code-mode-host`) is missing; the spawn error appeared again in Pass 2's log. All file contents and command outputs were fed to Codex in-prompt by this lane, and all execution (clone, install, tests, server smoke, scans, `gh` API checks) was performed by this lane directly.
