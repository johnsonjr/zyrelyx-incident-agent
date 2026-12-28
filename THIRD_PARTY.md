# Third-party disclosure

Version 1 of the application code, prompts and agent logic was developed during
the Dec 1–7, 2026 sprint window. Version 2 was developed on Dec 28, 2026.
Third-party libraries/APIs used:

| Library/API | Licence | Used for |
|---|---|---|
| fastapi | MIT | HTTP API and workspace page |
| uvicorn | BSD-3-Clause | ASGI server |
| opentelemetry-api | Apache-2.0 | Trace/span API |
| opentelemetry-sdk | Apache-2.0 | Tracing, exported to SQLite |
| pytest | MIT | Test suite |
| httpx | BSD-3-Clause | Test client for the API |
| OpenRouter API | Commercial API | Live LLM route (Claude Haiku 4.5), only when a key is configured |
| Anthropic Claude API | Commercial API | Optional direct LLM route (Claude Haiku 5.5), only when a key is configured |
