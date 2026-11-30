"""Security controls: password hashing, authentication guards, RBAC, ownership, and validation."""

from __future__ import annotations

import hashlib
import hmac
import math
import re
import secrets
import sqlite3
import time
import uuid
from functools import wraps
from pathlib import Path
from typing import Any, Callable, TypeVar

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from flask import abort, current_app, flash, g, redirect, request, session, url_for
from werkzeug.utils import secure_filename

from app.db import get_db, utc_now_iso

EMAIL_PATTERN = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")
SESSION_IDLE_TIMEOUT_SECONDS = 1800  # 30-minute idle timeout
SESSION_ABSOLUTE_TIMEOUT_SECONDS = 14400  # 4-hour absolute session cap
LOGIN_WINDOW_SECONDS = 300  # 5-minute sliding rate-limit window
MAX_FAILED_LOGINS = 5

F = TypeVar("F", bound=Callable[..., object])

_PASSWORD_HASHER = PasswordHasher(
    time_cost=2,
    memory_cost=65536,
    parallelism=1,
)
# Dummy Argon2id hash used when an email does not exist to keep login timing uniform.
_DUMMY_HASH = _PASSWORD_HASHER.hash("dummy-timing-equalizer-password")


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _PASSWORD_HASHER.hash(plain_password)


def verify_password(stored_hash: str, candidate_password: str) -> bool:
    """Verify a candidate password against an Argon2id hash without raising."""
    try:
        return bool(_PASSWORD_HASHER.verify(stored_hash, candidate_password))
    except (VerifyMismatchError, InvalidHashError):
        return False


def authenticate_user(email: str, password: str) -> sqlite3.Row | None:
    """Authenticate by email and password using parameterised query and Argon2id."""
    normalized_email = email.strip().lower()
    db = get_db()
    user = db.execute(
        """
        SELECT id, email, full_name, password_hash, role, cohort
        FROM users
        WHERE lower(email) = ?;
        """,
        (normalized_email,),
    ).fetchone()

    if user is None:
        verify_password(_DUMMY_HASH, password)
        return None

    if not verify_password(user["password_hash"], password):
        return None

    return user


def get_client_ip() -> str:
    """Return the request client IP honoring only trusted proxy WSGI configuration."""
    return (request.remote_addr or "unknown")[:64]


def _rate_limit_settings() -> tuple[int, int, int, int, int, int]:
    """Return configured (email_max, email_win, email_cd, ip_max, ip_win, ip_cd)."""
    cfg = current_app.config
    return (
        max(1, int(cfg.get("LOGIN_RATE_LIMIT_MAX_ATTEMPTS", MAX_FAILED_LOGINS))),
        max(1, int(cfg.get("LOGIN_RATE_LIMIT_WINDOW_SECONDS", LOGIN_WINDOW_SECONDS))),
        max(1, int(cfg.get("LOGIN_RATE_LIMIT_COOLDOWN_SECONDS", LOGIN_WINDOW_SECONDS))),
        max(1, int(cfg.get("LOGIN_IP_RATE_LIMIT_MAX_ATTEMPTS", 20))),
        max(1, int(cfg.get("LOGIN_IP_RATE_LIMIT_WINDOW_SECONDS", LOGIN_WINDOW_SECONDS))),
        max(1, int(cfg.get("LOGIN_IP_RATE_LIMIT_COOLDOWN_SECONDS", LOGIN_WINDOW_SECONDS))),
    )


def _cleanup_expired_rate_limits(db: sqlite3.Connection, now: float, max_window: int) -> None:
    """Remove expired cooldown rows and stale unlocked rate-limit buckets."""
    db.execute(
        """
        DELETE FROM login_rate_limits
        WHERE (locked_until > 0 AND locked_until <= ?)
           OR (locked_until <= 0 AND (? - window_started_at) >= ?);
        """,
        (now, now, max_window),
    )


def check_login_rate_limit(identifier: str, remote_addr: str) -> int | None:
    """Return remaining Retry-After seconds if email+IP or IP cooldown is active, else None."""
    email_key = f"{remote_addr}|{identifier.strip().lower()}"
    _, email_win, _, _, ip_win, _ = _rate_limit_settings()
    now = time.time()
    db = get_db()

    _cleanup_expired_rate_limits(db, now, max(email_win, ip_win))
    rows = db.execute(
        """
        SELECT scope, bucket_key, window_started_at, locked_until
        FROM login_rate_limits
        WHERE (scope = 'email_ip' AND bucket_key = ?)
           OR (scope = 'ip' AND bucket_key = ?);
        """,
        (email_key, remote_addr),
    ).fetchall()

    retry_after = 0
    for row in rows:
        locked_until = float(row["locked_until"])
        if locked_until > now:
            retry_after = max(retry_after, max(1, math.ceil(locked_until - now)))

    db.commit()
    return retry_after if retry_after > 0 else None


def is_login_rate_limited(identifier: str, remote_addr: str) -> bool:
    """Return True when either email+IP or per-IP cooldown is currently active."""
    return check_login_rate_limit(identifier, remote_addr) is not None


def _upsert_rate_limit_failure(
    db: sqlite3.Connection,
    scope: str,
    bucket_key: str,
    now: float,
    max_attempts: int,
    window_seconds: int,
    cooldown_seconds: int,
) -> None:
    """Atomically advance failure count and start cooldown on reaching max_attempts."""
    initial_lock = now + cooldown_seconds if max_attempts <= 1 else 0.0
    db.execute(
        """
        INSERT INTO login_rate_limits (
            scope, bucket_key, attempt_count, window_started_at, locked_until, updated_at
        )
        VALUES (?, ?, 1, ?, ?, ?)
        ON CONFLICT(scope, bucket_key) DO UPDATE SET
            attempt_count = CASE
                WHEN login_rate_limits.locked_until > excluded.updated_at
                    THEN login_rate_limits.attempt_count
                WHEN (excluded.updated_at - login_rate_limits.window_started_at) >= ?
                     OR (login_rate_limits.locked_until > 0 AND excluded.updated_at >= login_rate_limits.locked_until)
                    THEN 1
                ELSE login_rate_limits.attempt_count + 1
            END,
            window_started_at = CASE
                WHEN login_rate_limits.locked_until > excluded.updated_at
                    THEN login_rate_limits.window_started_at
                WHEN (excluded.updated_at - login_rate_limits.window_started_at) >= ?
                     OR (login_rate_limits.locked_until > 0 AND excluded.updated_at >= login_rate_limits.locked_until)
                    THEN excluded.updated_at
                ELSE login_rate_limits.window_started_at
            END,
            locked_until = CASE
                WHEN login_rate_limits.locked_until > excluded.updated_at
                    THEN login_rate_limits.locked_until
                WHEN (
                    CASE
                        WHEN (excluded.updated_at - login_rate_limits.window_started_at) >= ?
                             OR (login_rate_limits.locked_until > 0 AND excluded.updated_at >= login_rate_limits.locked_until)
                            THEN 1
                        ELSE login_rate_limits.attempt_count + 1
                    END
                ) >= ?
                    THEN excluded.updated_at + ?
                ELSE 0
            END,
            updated_at = excluded.updated_at;
        """,
        (
            scope,
            bucket_key,
            now,
            initial_lock,
            now,
            window_seconds,
            window_seconds,
            window_seconds,
            max_attempts,
            cooldown_seconds,
        ),
    )


def record_failed_login(identifier: str, remote_addr: str) -> None:
    """Persist failed login counters atomically for both email+IP and per-IP buckets."""
    email_key = f"{remote_addr}|{identifier.strip().lower()}"
    email_max, email_win, email_cd, ip_max, ip_win, ip_cd = _rate_limit_settings()
    now = time.time()
    db = get_db()
    _cleanup_expired_rate_limits(db, now, max(email_win, ip_win))
    _upsert_rate_limit_failure(db, "email_ip", email_key, now, email_max, email_win, email_cd)
    _upsert_rate_limit_failure(db, "ip", remote_addr, now, ip_max, ip_win, ip_cd)
    db.commit()


def clear_failed_logins(identifier: str, remote_addr: str) -> None:
    """Clear only the email+IP failure counter upon sign-in, preserving the per-IP counter."""
    email_key = f"{remote_addr}|{identifier.strip().lower()}"
    db = get_db()
    db.execute(
        "DELETE FROM login_rate_limits WHERE scope = 'email_ip' AND bucket_key = ?;",
        (email_key,),
    )
    db.commit()


def _current_ua_hash() -> str:
    """Return a short SHA-256 digest of the request User-Agent for session binding."""
    ua = request.headers.get("User-Agent", "")
    return hashlib.sha256(ua.encode("utf-8", errors="ignore")).hexdigest()[:24]


def log_security_event(
    event_type: str,
    outcome: str,
    details: str,
    *,
    actor: sqlite3.Row | None = None,
    actor_email: str | None = None,
    cohort: str | None = None,
    target_type: str | None = None,
    target_id: int | None = None,
    commit: bool = False,
) -> None:
    """Record a security-relevant event to the append-only audit_logs table."""
    resolved_actor = actor if actor is not None else g.get("user")
    actor_id = int(resolved_actor["id"]) if resolved_actor is not None else None
    resolved_email = (
        str(resolved_actor["email"])
        if resolved_actor is not None
        else (actor_email[:254] if actor_email else None)
    )
    actor_role = str(resolved_actor["role"]) if resolved_actor is not None else None
    resolved_cohort = (
        str(resolved_actor["cohort"])
        if resolved_actor is not None
        else (cohort or current_app.config["PORTAL_COHORT"])
    )
    ip_address = get_client_ip()

    db = get_db()
    db.execute(
        """
        INSERT INTO audit_logs (
            event_type, outcome, actor_id, actor_email, actor_role, cohort,
            target_type, target_id, ip_address, details, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            event_type[:64],
            outcome,
            actor_id,
            resolved_email,
            actor_role,
            resolved_cohort,
            target_type,
            target_id,
            ip_address,
            details[:300],
            utc_now_iso(),
        ),
    )
    if commit:
        db.commit()


def establish_user_session(user: sqlite3.Row) -> None:
    """Rotate and populate a clean server-signed session bound to User-Agent."""
    now = int(time.time())
    session.clear()
    session["user_id"] = user["id"]
    session["role"] = user["role"]
    session["session_id"] = secrets.token_urlsafe(16)
    session["ua_hash"] = _current_ua_hash()
    session["login_at"] = now
    session["last_seen_at"] = now
    session.permanent = True


def load_current_user() -> None:
    """Load the authenticated user and enforce session integrity, UA binding, and timeouts."""
    user_id = session.get("user_id")
    if user_id is None:
        g.user = None
        return

    now = int(time.time())
    last_seen = session.get("last_seen_at")
    login_at = session.get("login_at")
    if isinstance(last_seen, (int, float)) and (now - int(last_seen)) > SESSION_IDLE_TIMEOUT_SECONDS:
        session.clear()
        g.user = None
        return
    if isinstance(login_at, (int, float)) and (now - int(login_at)) > SESSION_ABSOLUTE_TIMEOUT_SECONDS:
        session.clear()
        g.user = None
        return

    stored_ua = session.get("ua_hash")
    if isinstance(stored_ua, str) and not hmac.compare_digest(stored_ua, _current_ua_hash()):
        session.clear()
        g.user = None
        return

    db = get_db()
    user = db.execute(
        "SELECT id, email, full_name, role, cohort FROM users WHERE id = ?;",
        (user_id,),
    ).fetchone()

    if user is None or (session.get("role") is not None and session.get("role") != user["role"]):
        session.clear()
        g.user = None
        return

    session["last_seen_at"] = now
    g.user = user


def login_required(view: F) -> F:
    """Require an authenticated session before accessing a route."""

    @wraps(view)
    def wrapped_view(*args: object, **kwargs: object) -> object:
        if g.get("user") is None:
            flash("Please sign in to access the portal.", "warning")
            return redirect(url_for("auth.login"))
        return view(*args, **kwargs)

    return wrapped_view  # type: ignore[return-value]


def role_required(*allowed_roles: str) -> Callable[[F], F]:
    """Enforce role-based access control on the server."""

    def decorator(view: F) -> F:
        @wraps(view)
        def wrapped_view(*args: object, **kwargs: object) -> object:
            user = g.get("user")
            if user is None:
                flash("Please sign in to access the portal.", "warning")
                return redirect(url_for("auth.login"))
            if user["role"] not in allowed_roles:
                abort(403)
            return view(*args, **kwargs)

        return wrapped_view  # type: ignore[return-value]

    return decorator


def get_authorized_feedback(
    feedback_id: int,
    user: sqlite3.Row,
    *,
    require_owner_new: bool = False,
    require_rep_cohort: bool = False,
) -> sqlite3.Row:
    """Fetch a feedback record and enforce cohort, role, ownership, and status rules."""
    db = get_db()
    feedback = db.execute(
        """
        SELECT
            f.id,
            f.author_id,
            f.cohort,
            f.title,
            f.category,
            f.description,
            f.status,
            f.created_at,
            f.updated_at,
            u.full_name AS author_name,
            u.email AS author_email
        FROM feedback AS f
        JOIN users AS u ON u.id = f.author_id
        WHERE f.id = ?;
        """,
        (feedback_id,),
    ).fetchone()

    if feedback is None:
        abort(404)

    if user["role"] == "rep":
        if require_owner_new:
            abort(403)
        if feedback["cohort"] not in current_app.config["ALLOWED_COHORTS"]:
            abort(403)
        return feedback

    if user["role"] != "student":
        abort(403)

    if require_rep_cohort:
        abort(403)

    # Student access rule: strict ownership + cohort boundary
    if feedback["author_id"] != user["id"] or feedback["cohort"] != user["cohort"]:
        abort(403)

    if require_owner_new and feedback["status"] != "New":
        abort(403)

    return feedback


def _normalize_text(value: str) -> str:
    """Strip NUL bytes, normalise CRLF newlines, and trim outer whitespace."""
    return value.replace("\x00", "").replace("\r\n", "\n").strip()


def validate_login_input(email: str, password: str) -> tuple[str, dict[str, str]]:
    """Validate and normalise login inputs before querying the database or hashing."""
    cleaned_email = email.replace("\x00", "").strip().lower()
    cleaned_secret = password.replace("\x00", "")
    errors: dict[str, str] = {}

    if not cleaned_email:
        errors["email"] = "Email address is required."
    elif len(cleaned_email) > 254 or not EMAIL_PATTERN.match(cleaned_email):
        errors["email"] = "Enter a valid email address (for example, name@example.com)."

    if not cleaned_secret:
        errors["cred"] = "Credential entry is required."
    elif len(cleaned_secret) < 8 or len(cleaned_secret) > 128:
        errors["cred"] = "Entered credential must be between 8 and 128 characters."

    return cleaned_email, errors


def _check_credential_complexity(candidate: str) -> str | None:
    """Validate length and character-class complexity for user credentials."""
    if len(candidate) < 8 or len(candidate) > 128:
        return "Must be between 8 and 128 characters."
    has_upper = any(ch.isupper() for ch in candidate)
    has_lower = any(ch.islower() for ch in candidate)
    has_digit = any(ch.isdigit() for ch in candidate)
    has_symbol = any(not ch.isalnum() for ch in candidate)
    if not (has_upper and has_lower and has_digit and has_symbol):
        return "Include uppercase, lowercase, a digit, and a symbol."
    return None


def validate_new_password_strength(candidate: str, current_secret: str) -> str | None:
    """Enforce password length and character-class complexity for account updates."""
    if len(candidate) < 8 or len(candidate) > 128:
        return "New password must be between 8 and 128 characters."
    if candidate == current_secret:
        return "New password must differ from your current password."
    return _check_credential_complexity(candidate)


def validate_registration_input(
    full_name: str,
    email: str,
    cohort: str,
    secret: str,
    confirm_secret: str,
    allowed_cohorts: tuple[str, ...],
) -> tuple[dict[str, str], dict[str, str]]:
    """Validate and normalize student account registration fields."""
    cleaned_name = " ".join(_normalize_text(full_name).split())
    cleaned_email = email.replace("\x00", "").strip().lower()
    cleaned_cohort = cohort.replace("\x00", "").strip()
    cleaned_secret = secret.replace("\x00", "")
    cleaned_confirm = confirm_secret.replace("\x00", "")

    cleaned = {
        "full_name": cleaned_name,
        "email": cleaned_email,
        "cohort": cleaned_cohort,
    }
    errors: dict[str, str] = {}

    if (
        len(cleaned_name) < 2
        or len(cleaned_name) > 80
        or sum(1 for ch in cleaned_name if ch.isalpha()) < 2
        or any(ch in cleaned_name for ch in ("<", ">", "{", "}"))
    ):
        errors["full_name"] = "Full name must be 2 to 80 letters without angle brackets."

    if not cleaned_email:
        errors["email"] = "Email address is required."
    elif len(cleaned_email) > 254 or not EMAIL_PATTERN.match(cleaned_email):
        errors["email"] = "Enter a valid email address (for example, name@example.com)."

    if cleaned_cohort not in allowed_cohorts:
        errors["cohort"] = "Please select Group A or Group B for MSc Cybersecurity."

    complexity_err = _check_credential_complexity(cleaned_secret)
    if complexity_err is not None:
        errors["cred"] = complexity_err

    if cleaned_confirm != cleaned_secret:
        errors["confirm"] = "Credential confirmation does not match."

    return cleaned, errors


def validate_feedback_input(
    title: str,
    category: str,
    description: str,
    allowed_categories: tuple[str, ...] | None = None,
) -> tuple[dict[str, str], dict[str, str]]:
    """Validate and normalise feedback submission fields on the server."""
    categories = allowed_categories or current_app.config["ALLOWED_CATEGORIES"]
    cleaned = {
        "title": _normalize_text(title),
        "category": _normalize_text(category),
        "description": _normalize_text(description),
    }
    errors: dict[str, str] = {}

    if len(cleaned["title"]) < 5 or len(cleaned["title"]) > 120:
        errors["title"] = "Title must be between 5 and 120 characters."

    if cleaned["category"] not in categories:
        errors["category"] = "Please select a valid feedback category."

    if len(cleaned["description"]) < 15 or len(cleaned["description"]) > 2000:
        errors["description"] = "Description must be between 15 and 2000 characters."

    return cleaned, errors


def validate_response_input(message: str) -> tuple[str, str | None]:
    """Validate class rep response text on the server."""
    cleaned = _normalize_text(message)
    if len(cleaned) < 5 or len(cleaned) > 1500:
        return cleaned, "Response must be between 5 and 1500 characters."
    return cleaned, None


def validate_status_transition(
    current_status: str,
    target_status: str,
    transitions: dict[str, tuple[str, ...]] | None = None,
) -> str | None:
    """Validate allowed status workflow transitions (New -> In Review -> Resolved)."""
    allowed_map = transitions or current_app.config["ALLOWED_STATUS_TRANSITIONS"]
    if target_status not in current_app.config["ALLOWED_STATUSES"]:
        return "Invalid status selected."
    if target_status == current_status:
        return "Submission is already in that status."
    if target_status not in allowed_map.get(current_status, ()):
        return f"Cannot transition status from {current_status} to {target_status}."
    return None


def _detect_safe_attachment_type(payload: bytes, ext: str) -> tuple[str, bool] | None:
    """Validate file magic bytes against an allow-listed extension to prevent MIME spoofing."""
    if ext == ".png" and payload.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", True
    if ext in (".jpg", ".jpeg") and payload.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", True
    if ext == ".gif" and (payload.startswith(b"GIF87a") or payload.startswith(b"GIF89a")):
        return "image/gif", True
    if ext == ".webp" and len(payload) >= 12 and payload[:4] == b"RIFF" and payload[8:12] == b"WEBP":
        return "image/webp", True
    if ext == ".pdf" and payload.startswith(b"%PDF-"):
        return "application/pdf", False
    if ext == ".txt":
        if b"\x00" in payload:
            return None
        try:
            payload.decode("utf-8")
        except UnicodeDecodeError:
            return None
        return "text/plain; charset=utf-8", False
    return None


def validate_uploaded_attachments(
    files: list[Any],
    *,
    existing_count: int = 0,
) -> tuple[list[dict[str, Any]], str | None]:
    """Validate uploaded files for count, size, extension allow-list, and magic bytes."""
    non_empty = [f for f in files if f and getattr(f, "filename", "")]
    if not non_empty:
        return [], None

    max_count = int(current_app.config["MAX_ATTACHMENTS_PER_TICKET"])
    if existing_count + len(non_empty) > max_count:
        return [], f"You can attach up to {max_count} files per submission."

    allowed_exts = tuple(current_app.config["ALLOWED_ATTACHMENT_EXTENSIONS"])
    max_bytes = int(current_app.config["MAX_CONTENT_LENGTH"])
    prepared: list[dict[str, Any]] = []
    total_bytes = 0

    for file_storage in non_empty:
        raw_name = Path(str(file_storage.filename)).name
        safe_display = secure_filename(raw_name)[:150]
        ext = Path(raw_name).suffix.lower()

        if not safe_display or ext not in allowed_exts:
            return [], (
                "Unsupported file type. Allowed formats: PNG, JPG, GIF, WEBP, PDF, and TXT."
            )

        payload = file_storage.read()
        size = len(payload)
        if size == 0:
            return [], f"File '{safe_display}' is empty."
        if size > max_bytes or (total_bytes + size) > max_bytes:
            return [], "Attached files exceed the 5 MB total upload limit."

        detected = _detect_safe_attachment_type(payload, ext)
        if detected is None:
            return [], f"File '{safe_display}' failed signature validation for {ext}."

        content_type, is_image = detected
        total_bytes += size
        prepared.append(
            {
                "original_filename": safe_display,
                "stored_filename": f"{uuid.uuid4().hex}{ext}",
                "content_type": content_type,
                "file_size": size,
                "is_image": 1 if is_image else 0,
                "payload": payload,
            }
        )

    return prepared, None


def persist_attachments(
    db: sqlite3.Connection,
    feedback_id: int,
    uploader_id: int,
    prepared_files: list[dict[str, Any]],
    created_at: str,
) -> None:
    """Write validated attachments to isolated non-static storage and record DB rows."""
    if not prepared_files:
        return

    upload_dir = Path(current_app.config["UPLOAD_FOLDER"]).resolve()
    upload_dir.mkdir(parents=True, exist_ok=True)
    written_paths: list[Path] = []

    try:
        for item in prepared_files:
            dest = (upload_dir / item["stored_filename"]).resolve()
            if dest.parent != upload_dir:
                raise ValueError("Unsafe upload path resolved.")
            dest.write_bytes(item["payload"])
            written_paths.append(dest)

            db.execute(
                """
                INSERT INTO attachments (
                    feedback_id, uploader_id, original_filename, stored_filename,
                    content_type, file_size, is_image, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    feedback_id,
                    uploader_id,
                    item["original_filename"],
                    item["stored_filename"],
                    item["content_type"],
                    item["file_size"],
                    item["is_image"],
                    created_at,
                ),
            )
    except Exception:
        for path in written_paths:
            path.unlink(missing_ok=True)
        raise


def remove_stored_attachment_files(stored_filenames: list[str]) -> None:
    """Delete attachment blobs from disk safely within UPLOAD_FOLDER."""
    if not stored_filenames:
        return
    upload_dir = Path(current_app.config["UPLOAD_FOLDER"]).resolve()
    for name in stored_filenames:
        target = (upload_dir / Path(name).name).resolve()
        if target.parent == upload_dir:
            target.unlink(missing_ok=True)
