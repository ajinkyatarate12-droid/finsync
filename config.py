"""
config.py - Application configuration for FinSync.

Loads settings from environment variables (with safe defaults for local
SQLite development) and supports switching to PostgreSQL in production.
"""

import os
from datetime import timedelta
from dotenv import load_dotenv

# Load environment variables from .env if present
load_dotenv()

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
INSTANCE_DIR = os.path.join(BASE_DIR, "instance")
os.makedirs(INSTANCE_DIR, exist_ok=True)


def _normalize_database_url(raw_url: str) -> str:
    """Normalize PostgreSQL URLs (e.g., postgres:// -> postgresql://) and default to instance/finsync.db."""
    if not raw_url:
        db_path = os.path.join(INSTANCE_DIR, "finsync.db")
        return f"sqlite:///{db_path}"
    if raw_url.startswith("postgres://"):
        return raw_url.replace("postgres://", "postgresql://", 1)
    if raw_url == "sqlite:///finsync.db":
        db_path = os.path.join(INSTANCE_DIR, "finsync.db")
        return f"sqlite:///{db_path}"
    return raw_url


class Config:
    """Base configuration shared across development and production."""

    SECRET_KEY = os.environ.get("SECRET_KEY") or "finsync-dev-secret-key-change-in-prod"
    SQLALCHEMY_DATABASE_URI = _normalize_database_url(os.environ.get("DATABASE_URL", ""))
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Session & Cookie Security
    REMEMBER_COOKIE_DURATION = timedelta(days=14)
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "False").lower() == "true"

    # CSRF Protection
    WTF_CSRF_ENABLED = os.environ.get("WTF_CSRF_ENABLED", "True").lower() == "true"
    WTF_CSRF_TIME_LIMIT = 3600

    # Optional Fernet key for encrypting sensitive sync metadata
    FINSYNC_ENCRYPTION_KEY = os.environ.get("FINSYNC_ENCRYPTION_KEY", "")

    # Server port
    PORT = int(os.environ.get("PORT", 5001))

    # Login rate limiting settings
    LOGIN_MAX_ATTEMPTS = 5
    LOGIN_WINDOW_SECONDS = 300  # 5 minutes

    # File upload limits (5 MB max for CSV statements)
    MAX_CONTENT_LENGTH = 5 * 1024 * 1024


class TestConfig(Config):
    """Configuration used by automated pytest suite."""

    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    WTF_CSRF_ENABLED = False
    SESSION_COOKIE_SECURE = False
