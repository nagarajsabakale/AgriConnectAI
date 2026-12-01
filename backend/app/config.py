"""Environment-backed application configuration."""

import os
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _database_url() -> str | None:
    """Return a psycopg 3 SQLAlchemy URL, or None when not configured."""
    url = os.getenv("DATABASE_URL")
    if not url:
        return None
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url.removeprefix("postgres://")
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url.removeprefix("postgresql://")
    return url


def get_config(name: str) -> dict:
    """Build configuration at app creation time, after root .env is loaded."""
    config = {
        "SECRET_KEY": os.getenv("SECRET_KEY"),
        "JWT_SECRET_KEY": os.getenv("JWT_SECRET_KEY"),
        "JWT_ACCESS_TOKEN_EXPIRES": timedelta(minutes=30),
        "GEMINI_API_KEY": os.getenv("GEMINI_API_KEY"),
        "GEMINI_MODEL": os.getenv("GEMINI_MODEL", "gemini-3.8-flash"),
        "GEMINI_TIMEOUT_SECONDS": os.getenv("GEMINI_TIMEOUT_SECONDS", "20"),
        "GEMINI_MAX_RETRIES": os.getenv("GEMINI_MAX_RETRIES", "2"),
        "GEMINI_RETRY_BASE_SECONDS": os.getenv("GEMINI_RETRY_BASE_SECONDS", "1"),
        "GEMINI_RETRY_MAX_DELAY_SECONDS": os.getenv("GEMINI_RETRY_MAX_DELAY_SECONDS", "10"),
        "DATA_GOV_IN_API_KEY": os.getenv("DATA_GOV_IN_API_KEY"),
        "DATA_GOV_IN_RESOURCE_ID": os.getenv("DATA_GOV_IN_RESOURCE_ID", "9ef84268-d588-465a-a308-a864a43d0070"),
        "FRONTEND_ORIGIN": os.getenv("FRONTEND_ORIGIN", "http://localhost:5173"),
        "GATEWAY_BASE_URL": os.getenv("GATEWAY_BASE_URL", "http://127.0.0.1:8000").rstrip("/"),
        "GATEWAY_CREDENTIAL_ENCRYPTION_KEY": os.getenv("GATEWAY_CREDENTIAL_ENCRYPTION_KEY"),
        "GATEWAY_TIMEOUT_SECONDS": float(os.getenv("GATEWAY_TIMEOUT_SECONDS", "10")),
        "GATEWAY_WEBHOOK_TOLERANCE_SECONDS": int(os.getenv("GATEWAY_WEBHOOK_TOLERANCE_SECONDS", "300")),
        "MAIL_SERVER": os.getenv("MAIL_SERVER"),
        "MAIL_PORT": int(os.getenv("MAIL_PORT", "587")),
        "MAIL_USERNAME": os.getenv("MAIL_USERNAME"),
        "MAIL_PASSWORD": os.getenv("MAIL_PASSWORD"),
        "MAIL_USE_TLS": os.getenv("MAIL_USE_TLS", "true").strip().lower() in {"1", "true", "yes"},
        "MAIL_DEFAULT_SENDER": os.getenv("MAIL_DEFAULT_SENDER"),
        "PUBLIC_APP_URL": os.getenv("PUBLIC_APP_URL", "http://localhost:5173").rstrip("/"),
        "SQLALCHEMY_DATABASE_URI": _database_url(),
        "SQLALCHEMY_TRACK_MODIFICATIONS": False,
        "SQLALCHEMY_ENGINE_OPTIONS": {"pool_pre_ping": True},
        "MAX_CONTENT_LENGTH": 5 * 1024 * 1024,
        "BID_MIN_INCREMENT": Decimal("1.00"),
        "UPLOAD_FOLDER": os.getenv(
            "UPLOAD_FOLDER", str(PROJECT_ROOT / "uploads" / "crop-listings")
        ),
        "PROFILE_PHOTO_FOLDER": os.getenv("PROFILE_PHOTO_FOLDER", str(PROJECT_ROOT / "uploads" / "profile-photos")),
        "DEBUG": name == "development",
        "TESTING": name == "testing",
    }
    return config
