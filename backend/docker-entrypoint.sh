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

# No --proxy-headers: uvicorn would trust the LEFTMOST X-Forwarded-For entry,
# which the client controls. The rate limiter instead keys on the rightmost
# entry (appended by the hosting proxy); see app/ratelimit.py.
exec uvicorn app.main:app \
    --host 0.0.0.0 \
    --port "${PORT:-8000}" \
    --no-proxy-headers
