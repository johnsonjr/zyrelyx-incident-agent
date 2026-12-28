# Devpost readiness

What is left before submitting v2. Nothing here has been done.

1. **Project URL.** Redeploy with [DEPLOY.md](DEPLOY.md) and check it with
   `scripts/smoke.py`, or leave the field empty. The v1 URL is down.
2. **Video.** `demo/demo-video.mp4` shows the first v1 build. Record the new
   workspace, or say in the submission which build the video shows.
3. **Story.** Paste the current `DEVPOST_STORY.md`. It has the v2 results.
4. **Live numbers.** The only live-model results are from v1. Re-measure with
   the command in the [README](README.md), or keep them labeled as v1.
5. **Rules.** v1 was built Dec 1–7 and v2 on Dec 28. Confirm that the event
   accepts work from both dates.
6. **Built with.** python, fastapi, opentelemetry, sqlite, docker. Add
   google-cloud-run only if the new deployment works.
