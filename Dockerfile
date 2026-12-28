FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ ./app/
COPY scenarios/ ./scenarios/

# A named volume mounted at /data inherits this ownership on first use.
RUN useradd --system --uid 10001 app && install -d -o app -g app /data
USER app
ENV TRACE_DB_PATH=/data/traces.sqlite PORT=8080
EXPOSE 8080

HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import os, urllib.request as u; u.urlopen(f\"http://127.0.0.1:{os.environ['PORT']}/health\", timeout=2)"]

# Cloud Run chooses the port through $PORT.
CMD ["sh", "-c", "exec uvicorn app.server:app --host 0.0.0.0 --port \"$PORT\""]
