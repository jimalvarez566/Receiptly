#!/bin/sh
# Container entrypoint for the Receiptly backend.
#
# Migrations are OFF by default. Set RUN_MIGRATIONS=true to run
# `alembic upgrade head` before starting the server (Alembic uses
# DATABASE_URL_DIRECT if set, otherwise DATABASE_URL).
set -e

if [ "${RUN_MIGRATIONS:-false}" = "true" ]; then
    echo "RUN_MIGRATIONS=true: running alembic upgrade head"
    alembic upgrade head
fi

# --proxy-headers + --forwarded-allow-ips='*': trust X-Forwarded-For from
# Render's proxy so request.client.host is the real client IP (slowapi keys
# its per-IP rate limits on it). Only safe because the container is reachable
# solely through Render's proxy.
exec uvicorn app.main:app \
    --host 0.0.0.0 \
    --port "${PORT:-8000}" \
    --proxy-headers \
    --forwarded-allow-ips='*'
