# Hosting record

## v2: free local hosting (current)

Judges reach v2 at https://zyrelyx-demo.tailfd8ca3.ts.net. It is a Docker Compose
stack on one Mac, shared by a free Tailscale Funnel tunnel.
There is no cloud project, API key or bill. Setup, sharing and troubleshooting
are in [docs/LOCAL_HOSTING.md](../docs/LOCAL_HOSTING.md).

```sh
docker compose up --build --detach --wait
python3 scripts/smoke_check.py
```

The Compose stack always runs the deterministic stub and needs no login. It includes
the judge workspace with claimed vs. observed values, the contrast page,
counterfactual notes on rejected claims, adaptive tool routing, and traces and run
limits that survive restarts. The eval suites and the live evaluation run from the
repository, not the container.

| Check | Where | Result |
|---|---|---|
| Compose stack becomes healthy | Linux AMD64, and CI on every pull request update | Pass |
| Smoke check: health, stub badge, a run with its saved trace, three false claims rejected, one claim judged on two incidents | Same | 5 of 5 |
| Trace still served after the container is replaced | Same | Pass |
| ARM64 image builds and the app loads | CI, under emulation | Pass |
| Smoke check on the Mac, under OrbStack | Commit `4892310`, Dec 28, 2026, 21:55 EST | 4 of 4 |
| Smoke check through the public address | Same commit, Dec 28, 22:35 EST | 4 of 4 |
| Limits through the tunnel: 31st run and 301st request in a minute refused, faked `X-Forwarded-For` ignored, a second network unaffected | Same commit, Dec 28, 22:12–22:25 EST | Pass |
| Pages, security headers and a run, from a cloud machine on another network | Dec 29, 2026, about 06:00 UTC | Pass |

The site runs whatever was last built on the Mac. Merging to `main` does not update
it: pull, rebuild and run the smoke check again. Not tested: a full week of uptime,
or the Mac recovering from a restart without help.

## v1: Google Cloud Run (retired)

v1 was deployed to Cloud Run in `us-central1` on Dec 5, 2026, from `main` commit
`ea4b3b1`, with the deterministic stub, 1 vCPU, 512 MiB and at most one instance.

**It no longer responds.** On Dec 29, 2026, at around 01:05 UTC, all 11
requests over about a minute returned HTTP 503 or 500. Its address has been removed from the docs,
and nothing in v2 depends on it.

These checks were made from a fresh session on Dec 5, 2026, at about 23:30 EST:

| Check | Result |
|---|---|
| `GET /` | 200 |
| `GET /health` | ok |
| `POST /run` (base alert) | 200 in 0.48s, 9 cited claims shipped, 3 rejected |
| `GET /traces` | listed the run's trace (16 spans) |
| `GET /traces/{trace_id}` | 200 |

One rejected claim was the planted TLS decoy. The draft said the certificate had
expired, but the cited evidence is a warning that it **expires in 29 days**.
