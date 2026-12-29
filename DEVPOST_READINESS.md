# Devpost readiness: what is left to fill in for v2

Draft: "Verified Incident Response — verification-first copilot"
(submit-to/32231, draft id 1330130). The deadline is Dec 31, 2026 at 8:45 pm IST
(15:15 UTC). Judging runs Jan 1–8, 2027. JJ makes the final submission.

See the [QA checkpoint](.qa/CHECKPOINT.md) for test evidence.

## Fields to fill or update

1. **"Try it out" link:** the public tunnel address. Start the stack and tunnel
   with [docs/LOCAL_HOSTING.md](docs/LOCAL_HOSTING.md), run
   `python3 scripts/smoke_check.py https://YOUR-ADDRESS`, and open it from
   another network before pasting. Replace the old Cloud Run address wherever the
   draft has it, because that service no longer responds.
2. **Video link:** `demo/demo-video.mp4` shows v1 on a live model. A new
   recording should follow [DEMO_SCRIPT.md](DEMO_SCRIPT.md). If the v1 video is
   kept, label it as v1.
3. **Repo link:** https://github.com/johnsonjr/zyrelyx-incident-agent. Judges see
   `main` by default, so check it holds v2 before submitting.
4. **Project story:** replace with the current [DEVPOST_STORY.md](DEVPOST_STORY.md).
5. **Built-with tags:** python, fastapi, opentelemetry, sqlite, docker,
   anthropic-claude, openrouter. The last two were used for v1's live runs.
6. **Remaining form steps:** complete whatever the manage page still lists
   (media, additional info, team). Note anything that needs JJ (e.g. an
   eligibility attestation — the students-only rule is an accepted risk on the
   record; answer truthfully, do not engineer around it).

## Already in the draft (check for old wording)

- Title: "Verified Incident Response — verification-first copilot"
- Elevator pitch and the first line of the story
- Disclosure line: it should give the Dec 1–31, 2026 window, credit
  THIRD_PARTY.md and name the Apache-2.0 license
