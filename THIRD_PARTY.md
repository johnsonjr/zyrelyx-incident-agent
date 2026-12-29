# Third-party disclosure

This project is licensed under the Apache License 2.0 (Apache-2.0); see
[LICENSE](LICENSE). The components below keep their own licenses.

All core application code, prompts and agent logic were developed within the
official Zyrelyx Global AI Hackathon submission window, Dec 1–31, 2026. The first
version, v1, is preserved on the branch `backup/submitted-v1-2026-12-05`. v2 was
rebuilt and polished from it in the same window.

## In the application and its container image

Versions are pinned in `requirements.txt`.

| Package | License | Used for |
|---|---|---|
| fastapi | MIT | HTTP API and server-rendered pages |
| opentelemetry-api | Apache-2.0 | Trace and span API |
| opentelemetry-sdk | Apache-2.0 | Tracing and trace export |
| uvicorn | BSD-3-Clause | ASGI server |
| annotated-doc | MIT | Installed with the packages above |
| annotated-types | MIT | Installed with the packages above |
| anyio | MIT | Installed with the packages above |
| click | BSD-3-Clause | Installed with the packages above |
| h11 | MIT | Installed with the packages above |
| httptools | MIT | Installed with the packages above |
| idna | BSD-3-Clause | Installed with the packages above |
| opentelemetry-semantic-conventions | Apache-2.0 | Installed with the packages above |
| pydantic | MIT | Installed with the packages above |
| pydantic_core | MIT | Installed with the packages above |
| python-dotenv | BSD-3-Clause | Installed with the packages above |
| PyYAML | MIT | Installed with uvicorn; also reads the CI and Compose files in tests |
| starlette | BSD-3-Clause | Installed with the packages above |
| typing-inspection | MIT | Installed with the packages above |
| typing_extensions | PSF-2.0 | Installed with the packages above |
| uvloop | MIT or Apache-2.0 | Installed with the packages above |
| watchfiles | MIT | Installed with the packages above |
| websockets | BSD-3-Clause | Installed with the packages above |

The image is built on the official `python:3.12-slim` image, which contains
Python (PSF-2.0) and Debian packages under their own licenses.

## Tests only

Versions are pinned in `requirements-dev.txt`. The image does not contain them.

| Package | License | Used for |
|---|---|---|
| httpx | BSD-3-Clause | Test client for the API |
| pytest | MIT | Test suite |
| certifi | MPL-2.0 | Installed with the packages above |
| httpcore | BSD-3-Clause | Installed with the packages above |
| iniconfig | MIT | Installed with the packages above |
| packaging | Apache-2.0 OR BSD-2-Clause | Installed with the packages above |
| pluggy | MIT | Installed with the packages above |
| Pygments | BSD-2-Clause | Installed with the packages above |

## Optional: HolmesGPT

Pinned in `requirements-holmes.txt`. The application, its image, its tests and CI run
without it, and none of its code is copied here. It is installed separately, only to
run Holmes live. See [Verified Holmes](docs/HOLMES.md).

| Package | License | Used for |
|---|---|---|
| holmesgpt | Apache-2.0 | A third-party SRE agent whose findings this app's verifier checks |
| litellm | MIT | Installed with holmesgpt; its model client |

holmesgpt installs about 180 more packages, each under its own license. A live run
calls OpenRouter with the model that the person running it chooses.

It ran live once, on Dec 29, 2026, with Claude Sonnet 5.6. The saved answer is the
work of HolmesGPT and that model, not of this project. It is in `evidence/holmes/`,
with a copy in `app/integrations/holmes/recordings/` for the workspace.

## Hosting, CI and media tools

None of these are in the application or its image.

| Tool | Terms | Used for |
|---|---|---|
| Docker and Compose | Apache-2.0 (engine) | Building and running the container |
| OrbStack | Commercial, free for personal use | Runs the container on the Mac that hosts the demo |
| Tailscale Funnel | Commercial service, free plan | Public address of the demo |
| GitHub Actions | Commercial service | CI, with `actions/checkout`, `actions/setup-python` (MIT), `docker/setup-qemu-action` and `docker/setup-buildx-action` (Apache-2.0) |
| Playwright | Apache-2.0 | Browser control for the v1 recording |
| ffmpeg | LGPL-2.1-or-later or GPL-2.0-or-later, depending on the build | Assembling the v1 recording |
| Piper, voice `en_US-amy-low` | MIT for Piper; the voice has its own model card | Synthetic narration in the v1 recording |

## AI coding tools

| Tool | Used for |
|---|---|
| Cursor agents | Wrote much of v2's code, tests and docs under JJ's direction. Their commits are authored as "Cursor Agent" |
| OpenAI Codex | Audited the published v1 repository, see [CODEX_QA_REPORT.md](CODEX_QA_REPORT.md), and reviewed v2's Dec 29 upgrade |

## External services

| Service | Terms | Used for |
|---|---|---|
| OpenRouter API | Commercial API | Optional live model route (Claude Haiku 4.5), only when a key is configured. Also `eval/live_run.py`, which evaluated Claude Sonnet 5.6, Gemini Helium and GPT-6.2 Sol on Dec 29, 2026. Without a key, that command only reads OpenRouter's public price lists |
| Anthropic Claude API | Commercial API | Optional direct model route (Claude Haiku 5.5), only when a key is configured |

The judge workspace, container and CI use neither service.
