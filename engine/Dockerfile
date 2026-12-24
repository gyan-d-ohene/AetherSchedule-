FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/shared:/app/engine \
    UVICORN_WORKERS=2

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY engine/requirements.txt /app/engine/requirements.txt
RUN pip install --no-cache-dir -r /app/engine/requirements.txt

COPY shared /app/shared
COPY engine /app/engine

# Non-root runtime user (uid 10001) owns the application tree.
RUN groupadd -g 10001 aether \
    && useradd -u 10001 -g 10001 -m -s /usr/sbin/nologin aether \
    && chown -R aether:aether /app
USER aether

EXPOSE 8001

# Liveness: the root healthz alias answers without touching the kill switch.
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8001/healthz || exit 1

# FastAPI never runs migrations — it attaches to the Django-owned schema.
# Shell form so ${UVICORN_WORKERS} expands from the environment at start time.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port 8001 --workers ${UVICORN_WORKERS:-2}"]
