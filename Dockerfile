# One image for local Compose hosting and Cloud Run. Every dependency ships
# ARM64 and AMD64 wheels, so it builds natively on either without a compiler.
FROM python:3.12-slim

# The free deterministic stub is the default. RUN_API_TOKEN stays unset: browser
# forms cannot send it, so setting it would lock judges out of the workspace.
ENV LLM_PROVIDER=stub \
    TRACE_DB_PATH=/data/traces.db

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# A new named volume copies the ownership of /data, so the app can write to it.
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app \
    && install -d -o app -g app /data

COPY app/ ./app/
COPY scenarios/ ./scenarios/

USER app

EXPOSE 8080

HEALTHCHECK --interval=10s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=3)"]

CMD ["uvicorn", "app.server:app", "--host", "0.0.0.0", "--port", "8080"]
