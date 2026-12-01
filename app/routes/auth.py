"""Authentication and account security routes: login, CSRF logout, and password management."""

from __future__ import annotations

import sqlite3

from flask import (
    Blueprint,
    current_app,
    flash,
    g,
    make_response,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from app.db import get_db, utc_now_iso
from app.security import (
    authenticate_user,
    check_login_rate_limit,
    clear_failed_logins,
    establish_user_session,
    get_client_ip,
    hash_password,
    log_security_event,
    login_required,
    record_failed_login,
    validate_login_input,
    validate_new_password_strength,
    validate_registration_input,
    verify_password,
)

auth_bp = Blueprint("auth", __name__)


def _dashboard_for_role(role: str) -> str:
    """Return the dashboard endpoint corresponding to a user's role."""
    if role == "rep":
        return url_for("rep.dashboard")
    return url_for("student.dashboard")


@auth_bp.route("/")
def index() -> object:
    """Redirect authenticated users to their role dashboard or show login."""
    if g.get("user") is not None:
        return redirect(_dashboard_for_role(g.user["role"]))
    return redirect(url_for("auth.login"))


def _render_auth_page(
    *,
    active_tab: str = "login",
    email_value: str = "",
    error_message: str | None = None,
    field_errors: dict[str, str] | None = None,
    reg_data: dict[str, str] | None = None,
    reg_error_message: str | None = None,
    reg_errors: dict[str, str] | None = None,
    retry_after_seconds: int | None = None,
    status_code: int = 200,
) -> tuple[str, int]:
    """Render the landing/auth page supporting both Sign In and Create Account views."""
    return (
        render_template(
            "login.html",
            active_tab=active_tab,
            email_value=email_value,
            error_message=error_message,
            field_errors=field_errors or {},
            reg_data=reg_data or {"full_name": "", "email": "", "cohort": ""},
            reg_error_message=reg_error_message,
            reg_errors=reg_errors or {},
            retry_after_seconds=retry_after_seconds,
            cohort=current_app.config["PORTAL_COHORT"],
            allowed_cohorts=current_app.config["ALLOWED_COHORTS"],
        ),
        status_code,
    )


@auth_bp.route("/login", methods=["GET", "POST"])
def login() -> object:
    """Authenticate a user and establish a rotated, server-signed session."""
    if g.get("user") is not None:
        return redirect(_dashboard_for_role(g.user["role"]))

    email_value = ""
    error_message = None
    field_errors: dict[str, str] = {}
    status_code = 200

    if request.method == "POST":
        raw_email = request.form.get("email", "")
        raw_password = request.form.get("password", "")
        email_value, field_errors = validate_login_input(raw_email, raw_password)
        client_ip = get_client_ip()
        retry_after = check_login_rate_limit(email_value or raw_email, client_ip)

        if retry_after is not None:
            log_security_event(
                "LOGIN_RATE_LIMITED",
                "DENIED",
                "Sign-in blocked during active throttling cooldown.",
                actor_email=email_value or raw_email[:120],
                commit=True,
            )
            html, _ = _render_auth_page(
                active_tab="login",
                email_value=email_value,
                error_message="Too many failed sign-in attempts. Please wait a few minutes and try again.",
                field_errors={},
                retry_after_seconds=retry_after,
                status_code=429,
            )
            response = make_response(html, 429)
            response.headers["Retry-After"] = str(retry_after)
            return response
        elif field_errors:
            error_message = "Please fix the validation errors below before signing in."
            status_code = 400
        else:
            user = authenticate_user(email_value, raw_password)
            if user is None:
                record_failed_login(email_value, client_ip)
                log_security_event(
                    "LOGIN_FAILED",
                    "DENIED",
                    "Invalid sign-in credentials submitted.",
                    actor_email=email_value,
                    commit=True,
                )
                # Generic error avoids confirming whether an email exists.
                error_message = "Invalid email or password."
            else:
                clear_failed_logins(email_value, client_ip)
                establish_user_session(user)
                log_security_event(
                    "LOGIN_SUCCESS",
                    "SUCCESS",
                    "Authenticated session established with client fingerprint.",
                    actor=user,
                    commit=True,
                )
                flash(f"Welcome back, {user['full_name']}.", "success")
                return redirect(_dashboard_for_role(user["role"]))

    return _render_auth_page(
        active_tab="login",
        email_value=email_value,
        error_message=error_message,
        field_errors=field_errors,
        status_code=status_code,
    )


@auth_bp.route("/register", methods=["GET", "POST"])
def register() -> object:
    """Create a new student account assigned strictly to MSc Cybersecurity Group A or B."""
    if g.get("user") is not None:
        return redirect(_dashboard_for_role(g.user["role"]))

    reg_data = {"full_name": "", "email": "", "cohort": ""}
    reg_errors: dict[str, str] = {}
    reg_error_message: str | None = None
    status_code = 200

    if request.method == "POST":
        allowed_cohorts = current_app.config["ALLOWED_COHORTS"]
        reg_data, reg_errors = validate_registration_input(
            request.form.get("full_name", ""),
            request.form.get("email", ""),
            request.form.get("cohort", ""),
            request.form.get("password", ""),
            request.form.get("confirm_password", ""),
            allowed_cohorts,
        )

        if reg_errors:
            reg_error_message = "Please fix the validation errors below before creating your account."
            status_code = 400
        else:
            db = get_db()
            existing = db.execute(
                "SELECT id FROM users WHERE lower(email) = ?;",
                (reg_data["email"],),
            ).fetchone()
            if existing is not None:
                reg_errors["email"] = "An account with this email already exists. Try signing in instead."
                reg_error_message = "Unable to create account with the provided email address."
                status_code = 409
                log_security_event(
                    "REGISTER_FAILED",
                    "DENIED",
                    "Registration rejected because email is already registered.",
                    actor_email=reg_data["email"],
                    cohort=reg_data["cohort"],
                    commit=True,
                )
            else:
                now = utc_now_iso()
                pw_hash = hash_password(request.form.get("password", ""))
                try:
                    # Self-registered users are always assigned the 'student' role server-side.
                    cursor = db.execute(
                        """
                        INSERT INTO users (email, full_name, password_hash, role, cohort, created_at)
                        VALUES (?, ?, ?, 'student', ?, ?);
                        """,
                        (reg_data["email"], reg_data["full_name"], pw_hash, reg_data["cohort"], now),
                    )
                    new_user_id = int(cursor.lastrowid)
                    new_user = db.execute(
                        "SELECT id, email, full_name, role, cohort FROM users WHERE id = ?;",
                        (new_user_id,),
                    ).fetchone()
                    log_security_event(
                        "ACCOUNT_CREATED",
                        "SUCCESS",
                        f"Student account registered for {reg_data['cohort']}.",
                        actor=new_user,
                        target_type="user",
                        target_id=new_user_id,
                    )
                    db.commit()
                except sqlite3.IntegrityError:
                    db.rollback()
                    reg_errors["email"] = "An account with this email already exists. Try signing in instead."
                    reg_error_message = "Unable to create account with the provided email address."
                    status_code = 409
                else:
                    flash(
                        f"Account created for {new_user['full_name']} ({new_user['cohort']}). Please sign in with your registered email and password.",
                        "success",
                    )
                    return redirect(url_for("auth.login"))

    return _render_auth_page(
        active_tab="register",
        reg_data=reg_data,
        reg_error_message=reg_error_message,
        reg_errors=reg_errors,
        status_code=status_code,
    )


@auth_bp.route("/account", methods=["GET"])
@login_required
def account() -> str:
    """Display signed-in user's profile and password security settings."""
    db = get_db()
    user_row = db.execute(
        "SELECT id, email, full_name, role, cohort, created_at FROM users WHERE id = ?;",
        (g.user["id"],),
    ).fetchone()
    return render_template("account.html", profile=user_row, errors={})


@auth_bp.route("/account/password", methods=["POST"])
@login_required
def change_password() -> object:
    """Allow an authenticated user to change their password after verifying the current one."""
    current_password = request.form.get("current_password", "")
    new_password = request.form.get("new_password", "")
    confirm_password = request.form.get("confirm_password", "")

    db = get_db()
    user_row = db.execute(
        "SELECT id, email, full_name, password_hash, role, cohort, created_at FROM users WHERE id = ?;",
        (g.user["id"],),
    ).fetchone()

    errors: dict[str, str] = {}
    if not current_password or not verify_password(user_row["password_hash"], current_password):
        errors["current"] = "Current password is incorrect."
    strength_error = validate_new_password_strength(new_password, current_password)
    if strength_error is not None:
        errors["new"] = strength_error
    if new_password != confirm_password:
        errors["confirm"] = "Password confirmation does not match."

    if errors:
        log_security_event(
            "PASSWORD_CHANGE_FAILED",
            "DENIED",
            "Credential update failed validation checks.",
            actor=user_row,
            target_type="user",
            target_id=int(user_row["id"]),
            commit=True,
        )
        return render_template("account.html", profile=user_row, errors=errors), 400

    db.execute(
        "UPDATE users SET password_hash = ? WHERE id = ?;",
        (hash_password(new_password), g.user["id"]),
    )
    log_security_event(
        "PASSWORD_CHANGED",
        "SUCCESS",
        "User credential updated and active session rotated.",
        actor=user_row,
        target_type="user",
        target_id=int(user_row["id"]),
    )
    db.commit()
    establish_user_session(user_row)
    flash("Your password has been updated and your session refreshed.", "success")
    return redirect(url_for("auth.account"))


@auth_bp.route("/logout", methods=["POST"])
@login_required
def logout() -> object:
    """Clear the authenticated session via POST + CSRF."""
    log_security_event(
        "LOGOUT",
        "SUCCESS",
        "User signed out and cleared session.",
        actor=g.user,
        commit=True,
    )
    session.clear()
    flash("You have been signed out securely.", "info")
    return redirect(url_for("auth.login"))
