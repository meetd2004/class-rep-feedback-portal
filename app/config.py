"""Application configuration loaded from environment variables with secure defaults."""

from __future__ import annotations

import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_or_create_instance_key() -> str:
    """Return SECRET_KEY from env or persist a single random instance key across local restarts."""
    env_val = os.environ.get("SECRET_KEY")
    if env_val:
        return env_val

    key_file = BASE_DIR / "instance" / ".secret_key"
    try:
        if key_file.is_file():
            existing = key_file.read_text(encoding="utf-8").strip()
            if len(existing) >= 32:
                return existing
        key_file.parent.mkdir(parents=True, exist_ok=True)
        generated = secrets.token_hex(32)
        key_file.write_text(generated, encoding="utf-8")
        return generated
    except OSError:
        return secrets.token_hex(32)


class Config:
    """Base configuration with secure session and cookie defaults."""

    SECRET_KEY: str = _load_or_create_instance_key()
    PORTAL_COHORT: str = os.environ.get("PORTAL_COHORT", "MSc Cybersecurity Group B")
    DATABASE_PATH: str = os.environ.get(
        "DATABASE_PATH", str(BASE_DIR / "instance" / "feedback_portal.db")
    )
    UPLOAD_FOLDER: str = os.environ.get(
        "UPLOAD_FOLDER", str(BASE_DIR / "instance" / "uploads")
    )
    MAX_CONTENT_LENGTH: int = 5 * 1024 * 1024  # 5 MB max request upload size
    MAX_ATTACHMENTS_PER_TICKET: int = 3
    ALLOWED_ATTACHMENT_EXTENSIONS: tuple[str, ...] = (
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".pdf",
        ".txt",
    )

    # Session & Cookie Security (SR2)
    SESSION_COOKIE_NAME: str = "crfp_session"
    SESSION_COOKIE_HTTPONLY: bool = True
    SESSION_COOKIE_SAMESITE: str = "Lax"
    SESSION_COOKIE_SECURE: bool = (
        os.environ.get("SESSION_COOKIE_SECURE", "false").lower() == "true"
    )
    PERMANENT_SESSION_LIFETIME: int = 3600  # 1 hour session timeout

    # CSRF Protection (SR2)
    WTF_CSRF_ENABLED: bool = True
    WTF_CSRF_TIME_LIMIT: int = 3600

    # Login Throttling & Trusted Proxy Defaults
    LOGIN_RATE_LIMIT_MAX_ATTEMPTS: int = max(
        1, int(os.environ.get("LOGIN_RATE_LIMIT_MAX_ATTEMPTS", "5"))
    )
    LOGIN_RATE_LIMIT_WINDOW_SECONDS: int = max(
        1, int(os.environ.get("LOGIN_RATE_LIMIT_WINDOW_SECONDS", "300"))
    )
    LOGIN_RATE_LIMIT_COOLDOWN_SECONDS: int = max(
        1, int(os.environ.get("LOGIN_RATE_LIMIT_COOLDOWN_SECONDS", "300"))
    )
    LOGIN_IP_RATE_LIMIT_MAX_ATTEMPTS: int = max(
        1, int(os.environ.get("LOGIN_IP_RATE_LIMIT_MAX_ATTEMPTS", "20"))
    )
    LOGIN_IP_RATE_LIMIT_WINDOW_SECONDS: int = max(
        1, int(os.environ.get("LOGIN_IP_RATE_LIMIT_WINDOW_SECONDS", "300"))
    )
    LOGIN_IP_RATE_LIMIT_COOLDOWN_SECONDS: int = max(
        1, int(os.environ.get("LOGIN_IP_RATE_LIMIT_COOLDOWN_SECONDS", "300"))
    )
    TRUST_PROXY_HOPS: int = max(0, int(os.environ.get("TRUST_PROXY_HOPS", "0")))

    # Domain Constants
    ALLOWED_ROLES: tuple[str, ...] = ("student", "rep")
    ALLOWED_COHORTS: tuple[str, ...] = (
        "MSc Cybersecurity Group A",
        "MSc Cybersecurity Group B",
    )
    ALLOWED_CATEGORIES: tuple[str, ...] = (
        "Lectures",
        "Assessments",
        "Timetables",
        "Learning Resources",
    )
    ALLOWED_STATUSES: tuple[str, ...] = ("New", "In Review", "Resolved")
    ALLOWED_STATUS_TRANSITIONS: dict[str, tuple[str, ...]] = {
        "New": ("In Review", "Resolved"),
        "In Review": ("Resolved",),
        "Resolved": (),
    }


class TestConfig(Config):
    """Configuration overrides for automated testing."""

    TESTING: bool = True
    SECRET_KEY: str = "test-secret-key-not-used-in-production"
    SESSION_COOKIE_SECURE: bool = False
