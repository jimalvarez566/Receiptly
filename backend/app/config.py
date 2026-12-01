from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
    )

    # Database
    DATABASE_URL: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/fraud_detection"

    # Application
    DEBUG: bool = False
    SECRET_KEY: str = "change-me-in-production"
    CORS_ORIGINS: str = "http://localhost:3000,http://localhost:5173"

    # File Storage
    UPLOAD_DIR: str = "./uploads"
    MAX_FILE_SIZE_MB: int = 10

    # PP-OCRv6 model size for receipt OCR; small is ~3x faster than medium
    OCR_PADDLE_MODEL: Literal["tiny", "small", "medium"] = "small"

    # AI APIs (Phase 2)
    CLAUDE_API_KEY: str = ""
    GEMINI_API_KEY: str = ""

    # Supabase
    SUPABASE_URL: str = ""
    SUPABASE_JWT_SECRET: str = ""
    SUPABASE_SERVICE_ROLE_KEY: str = ""
    SUPABASE_STORAGE_BUCKET: str = "receipts"
    RECEIPT_IMAGE_URL_TTL_SECONDS: int = 300

    # Database — DATABASE_URL_DIRECT (falls back to DATABASE_URL) is used by
    # Alembic; DATABASE_URL is used by the app runtime. With Supabase, set both
    # to the session pooler string (port 5432); the direct host is IPv6-only and
    # the transaction pooler (6543) breaks asyncpg prepared statements.
    DATABASE_URL_DIRECT: str = ""

    # Invitations
    INVITE_TTL_DAYS: int = 7

    # Feature Flags
    ENABLE_GEMINI_VISION: bool = False
    ENABLE_ANOMALY_DETECTION: bool = False
    ENABLE_AI_ANALYSIS: bool = False

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",")]

    @property
    def max_file_size_bytes(self) -> int:
        return self.MAX_FILE_SIZE_MB * 1024 * 1024

    @property
    def upload_path(self) -> Path:
        path = Path(self.UPLOAD_DIR)
        path.mkdir(parents=True, exist_ok=True)
        return path


settings = Settings()
