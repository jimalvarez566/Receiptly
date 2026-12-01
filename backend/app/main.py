import asyncio
import logging

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import text
from fastapi.middleware.cors import CORSMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from app.api.v1 import auth_routes, invitations, policy_rules, receipts, tenants
from app.api.v1.receipts import limiter
from app.config import settings
from app.database import engine

logger = logging.getLogger(__name__)

logging.basicConfig(
    level=logging.DEBUG if settings.DEBUG else logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

app = FastAPI(
    title="Expense Fraud Detection API",
    description="AI-powered system for detecting fraudulent expense reports",
    version="0.1.0",
)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(receipts.router, prefix="/api/v1")
app.include_router(tenants.router, prefix="/api/v1")
app.include_router(policy_rules.router, prefix="/api/v1")
app.include_router(auth_routes.router, prefix="/api/v1")
app.include_router(invitations.router, prefix="/api/v1")


@app.get("/health")
async def health_check() -> dict[str, str]:
    return {"status": "ok"}


DB_HEALTH_TIMEOUT_SECONDS = 10


async def _select_one() -> None:
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))


@app.get("/health/db")
async def health_db() -> JSONResponse:
    """Readiness check: confirm the database answers a trivial query.

    Handy for monitoring and for checking that a tunnel or hosted backend
    can reach Supabase. Never returns exception text or connection details.
    """
    try:
        await asyncio.wait_for(_select_one(), DB_HEALTH_TIMEOUT_SECONDS)
    except Exception as exc:  # noqa: BLE001 — any failure means "not ready"
        logger.warning("Database readiness check failed: %s", type(exc).__name__)
        return JSONResponse(status_code=503, content={"status": "unavailable"})
    return JSONResponse(content={"status": "ok"})
