# Devpost readiness — what the post-deploy browser pass must fill

Draft: "Verified Incident Response — verification-first copilot"
(submit-to/32231, draft id 1330130, 2/5 steps at creation).
Everything below is for the browser pass AFTER the Cloud Run deploy
(Bolt B3) lands. Do not submit from the pass — Gate 2 + JJ's click
close the run.

## Remediation sprint

The local stub candidate is the branch under review. See the
[QA checkpoint](.qa/CHECKPOINT.md) for test evidence and the readiness decision.
The existing video shows the pre-remediation build. The hosted URL, current
live-provider validation, and any Devpost updates are pending.

## Fields still to fill / update in the draft

1. **Live demo / project URL field** ← the Cloud Run URL from the B3
   deploy. Verify it returns 200 and runs the incident before pasting.
2. **Video link field** ← upload `demo/demo-video.mp4` (179s) to the
   video host and paste the link with its recording date and revision.
   A new recording should show the current verified report boundary and
   identify the environment and provider used.
3. **Repo link field** ← https://github.com/johnsonjr/zyrelyx-incident-agent
   (ready now; confirm the push has landed and the tree is public).
4. **Project story / description** ← replace with the final
   `DEVPOST_STORY.md` (numbers + links already filled; the story's
   "Live deployment" line in Links must match field 1 once deployed).
5. **Built-with tags** ← python, fastapi, opentelemetry,
   anthropic-claude, openrouter, google-cloud-run (add the last only
   once the deploy is real).
6. **Remaining form steps (3/5 at draft creation)** ← whatever the
   manage page still lists (media/additional-info/team fields were
   left untouched at draft creation); walk them in the pass and note
   anything that needs JJ (e.g. an eligibility attestation — the
   students-only rule is an accepted risk on the record; answer
   truthfully, do not engineer around it).

## Already in the draft (verify, don't redo)

- Title: "Verified Incident Response — verification-first copilot"
- Elevator pitch + story first line (full original title)
- Disclosure line (Dec 1–7 window; THIRD_PARTY.md credit)
- Built-with: python, opentelemetry (extend per field 5)
