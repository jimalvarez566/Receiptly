# Receiptly backend — FastAPI + Tesseract OCR.
# Built by Render (render.yaml) with the build context set to ./backend.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8000 \
    RUN_MIGRATIONS=false

# OCR system dependencies: tesseract (pytesseract) and poppler (pdf2image).
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr poppler-utils \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Non-root runtime user; it owns /app so the local uploads fallback dir works.
RUN useradd --create-home --uid 10001 appuser

COPY --chown=appuser:appuser . .
RUN chmod +x docker-entrypoint.sh

USER appuser

EXPOSE 8000

# docker-entrypoint.sh optionally runs `alembic upgrade head` (only when
# RUN_MIGRATIONS=true), then execs uvicorn with --proxy-headers so the
# slowapi per-IP limits key on the real client behind Render's proxy.
ENTRYPOINT ["./docker-entrypoint.sh"]
