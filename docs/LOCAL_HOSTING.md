# Local hosting on a Mac

Run the judge workspace on an Apple Silicon Mac with
[OrbStack](https://orbstack.dev) and share it through a free tunnel. The image
builds natively for ARM64. Nothing here calls a paid API.

## Start it

Install OrbStack (`brew install orbstack`), open it once, then from the
repository root:

```sh
docker compose up --build --detach --wait
```

`--wait` returns when the container is healthy and fails if it does not get
there. Leave off `--detach --wait` to watch the logs instead.

OrbStack is free for personal, non-commercial use. Check its
[licensing page](https://docs.orbstack.dev/licensing) if that may not be you.

## Check it

```sh
curl -fsS http://127.0.0.1:8080/health     # {"status":"ok"}
open http://127.0.0.1:8080/                # the workspace, marked "Deterministic stub mode"
python3 scripts/smoke_check.py             # exits 0 only if every check passes
```

The smoke check covers `/health`, the workspace page, a stub run with its saved
trace, a run with three false claims that must all be rejected, and one claim that
must be rejected on INC-001 and ship on INC-002. If the Mac has no `python3`, use
the container's:

```sh
docker compose exec -T app python - < scripts/smoke_check.py
```

## Keep these two settings

| Setting | Value | Why |
|---|---|---|
| `LLM_PROVIDER` | `stub` | Runs are deterministic and free |
| `RUN_API_TOKEN` | not set | Browser forms cannot send it, so every judge would get a 401 |

`compose.yaml` fixes the first and omits the second. It does not read your shell
or a `.env` file for either, so a provider key on your Mac never reaches the
container. The smoke check fails if either setting is wrong.

## Traces and run limits

The 50 most recent traces are stored in SQLite at `/data/traces.db`, on the
`traces` volume. Recent run counts are in `/data/rate_limits.db` beside it, so
restarting doesn't reset the run limit. To see a trace survive a new container,
copy its ID from the smoke check output:

```sh
docker compose down && docker compose up --detach --wait
curl -fsS http://127.0.0.1:8080/traces/TRACE_ID
```

`docker compose down --volumes` deletes both files. Reports themselves are not
stored.

## Share it with judges, Jan 1–8

The current public address is https://zyrelyx-demo.tailfd8ca3.ts.net.

The app listens only on the Mac itself, so run the tunnel on the Mac too.
Anyone with the link can use the workspace and read `/traces`. Everything there
is synthetic, but judges should not type private text into it.

### Tailscale Funnel (recommended)

The address stays the same all week, on a free Tailscale account.

```sh
tailscale funnel --bg 8080
tailscale funnel status      # shows the https://<machine>.<tailnet>.ts.net address
```

Renaming the machine changes the address. After a rename, run the first command
again, then the smoke check against the new address.

The first run may ask you to approve Funnel and HTTPS for your account. If the
`tailscale` command is missing, turn on the command line tool in the Tailscale
app's settings. Stop sharing with `tailscale funnel reset`.

### Cloudflare quick tunnel (backup)

No account needed, but the address changes every time it starts, and Cloudflare
offers it for testing with no uptime guarantee.

```sh
brew install cloudflared
cloudflared tunnel --url http://127.0.0.1:8080
```

### Before sending the link

1. Run the smoke check through the public address:
   `python3 scripts/smoke_check.py https://YOUR-ADDRESS`
2. Open the link on a phone with Wi-Fi turned off.
3. Keep the Mac awake: plug it in, leave the lid open and run `caffeinate -s`.
   The link stops working while the Mac sleeps.
4. Set OrbStack and Tailscale to open at login. The container restarts by
   itself once OrbStack is running.

## Protections

Bots scan public addresses. Judges need no login, so the app limits what an
anonymous visitor can do:

| Protection | Setting |
|---|---|
| Container | 512 MB of memory, 1 CPU, 64 processes and threads, 32 MB `/tmp`, read-only files, no root and no capabilities |
| Requests | 300 a minute per visitor and 1,200 in total, then 429. `/health` is exempt |
| Runs | 30 a minute per visitor. 120 a minute and 4 at once, shared by everyone |
| Request bodies | 64 KB at most, then 413. The run routes allow 8 KB or 16 KB |
| Browser | A Content Security Policy that blocks inline and third-party code, and headers that stop framing and content sniffing |
| Scanners | `/docs`, `/redoc` and `/openapi.json` return 404. `/robots.txt` asks crawlers to stay away |

Visitors are told apart by the last address in `X-Forwarded-For`. Tailscale
Funnel sets that header itself, so a visitor cannot fake it. IPv6 visitors are
counted by /64 network. Request counts are kept in memory and reset on restart.

What this does not stop:

- **Four or more addresses together can use up the shared run limit.** Judges can
  still open pages and traces, but new runs get a 429 until the minute passes.
- **A bot's runs push out older traces**, since only the newest 50 are kept.
- **A flood from many addresses** can reach the total and block everyone for up
  to a minute at a time. `tailscale funnel reset` takes the app offline.

Leave `ENABLE_API_DOCS` unset in `compose.yaml`. Set it to `1` only when running
the server locally: `/docs` and `/redoc` load scripts from a CDN, so they get a
looser policy.

## Limits and troubleshooting

- **"Too many requests" (429):** one address made 300 requests in a minute, or
  all visitors made 1,200. The message says how long to wait. Judges behind one
  office network share an address.
- **"Too many runs from your address" (429):** one address started 30 runs in a
  minute. Judges behind one office network share this too.
- **"Too many runs in the last minute" (429):** all judges share 120 runs per
  minute. The page says how long to wait.
- **"Other runs are still in progress" (429):** four runs are already going. Try
  again in a few seconds.
- **"The run limit could not be checked" (503):** something is holding
  `/data/rate_limits.db`. Close any SQLite tool that has it open, then check
  `docker compose logs app`.
- **Port 8080 is in use:** change the first `8080` under `ports` in
  `compose.yaml`, then use the new port for the smoke check and tunnel.
- **Marked unhealthy:** run `docker compose ps` and `docker compose logs app`.
  Docker restarts a container that exits, but not one that is only unhealthy;
  use `docker compose restart app` for that.
- **After pulling new code:** run the start command again to rebuild.
