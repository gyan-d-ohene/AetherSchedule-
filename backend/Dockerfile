FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/shared:/app/backend \
    DJANGO_SETTINGS_MODULE=config.settings

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
        curl procps gettext-base xmlsec1 espeak-ng \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt

# Optional heavy OSS stack (Coqui XTTS v2 voice cloning etc.) — opt-in build:
#   docker compose build --build-arg INSTALL_CC_HEAVY=1
# The voice engine degrades gracefully (espeak-ng -> tone) when skipped.
ARG INSTALL_CC_HEAVY=0
COPY backend/requirements-cc-heavy.txt /app/backend/requirements-cc-heavy.txt
RUN if [ "$INSTALL_CC_HEAVY" = "1" ]; then \
        pip install --no-cache-dir -r /app/backend/requirements-cc-heavy.txt; \
    fi

COPY shared /app/shared
COPY backend /app/backend

COPY backend/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN chmod +x /usr/local/bin/docker-entrypoint.sh \
    && mkdir -p /app/var/uploads /app/var/reports /data/aether \
    && chown -R 1000:1000 /app/var /data/aether

# 4.1: run as a non-root user (mirrors engine/Dockerfile). The writable
# volumes (/app/var named volume; /data/aether created by the image so a
# named/bind mount inherits the ownership) are owned by uid 1000. The
# bootstrap store on the HOST must be readable by uid 1000 —
# scripts/bootstrap_setup.py chowns it to 1000:1000 / chmod 0640 when run as
# root, and the documented --export flow passes secrets via compose env.
USER 1000:1000

EXPOSE 8000
ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "4"]
