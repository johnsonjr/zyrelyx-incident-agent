# Third-party disclosure

All core application code, prompts and agent logic were developed during the
Dec 1–7, 2026 sprint window. Third-party libraries/APIs used:

| Library/API | Licence | Used for |
|---|---|---|
| fastapi | MIT | HTTP API + status/traces pages |
| uvicorn | BSD-3-Clause | ASGI server |
| opentelemetry-api | Apache-2.0 | Trace/span API |
| opentelemetry-sdk | Apache-2.0 | In-memory tracing + trace export |
| pytest | MIT | Test suite |
| httpx | BSD-3-Clause | Test client for the API |
| OpenRouter API | Commercial API | Live LLM route (Claude Haiku 4.5), only when a key is configured |
| Anthropic Claude API | Commercial API | Optional direct LLM route (Claude Haiku 5.5), only when a key is configured |
