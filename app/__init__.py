"""Flask application factory, security headers, CSRF setup, and error handling."""

from __future__ import annotations

from typing import Any

from flask import Flask, Response, flash, g, jsonify, redirect, render_template, request, session, url_for
from flask_wtf.csrf import CSRFError, CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix

from app.config import Config
from app.db import close_db, init_db_and_seed, reset_and_seed_db
from app.security import hash_password, load_current_user, log_security_event

csrf = CSRFProtect()


def create_app(test_config: dict[str, Any] | type[Config] | None = None) -> Flask:
    """Create and configure the Class Rep Feedback Portal Flask application."""
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(Config)

    if test_config is not None:
        if isinstance(test_config, dict):
            app.config.from_mapping(test_config)
        else:
            app.config.from_object(test_config)

    proxy_hops = int(app.config.get("TRUST_PROXY_HOPS", 0) or 0)
    if proxy_hops > 0:
        app.wsgi_app = ProxyFix(  # type: ignore[method-assign]
            app.wsgi_app,
            x_for=proxy_hops,
            x_proto=proxy_hops,
            x_host=proxy_hops,
        )

    csrf.init_app(app)
    app.before_request(load_current_user)
    app.teardown_appcontext(close_db)

    from app.routes import register_blueprints
    from app.routes.rep import get_rep_queue_counts

    register_blueprints(app)

    @app.context_processor
    def inject_rep_sidebar_counts() -> dict[str, Any]:
        """Provide live ticket counts across all Admin Console pages."""
        user = g.get("user")
        if user is not None and user["role"] == "rep":
            return {"rep_sidebar_counts": get_rep_queue_counts()}
        return {"rep_sidebar_counts": None}

    @app.after_request
    def apply_security_headers(response: Response) -> Response:
        """Attach defense-in-depth HTTP security headers to every response."""
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = (
            "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
        )
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "style-src 'self'; "
            "script-src 'self'; "
            "img-src 'self' data:; "
            "object-src 'none'; "
            "form-action 'self'; "
            "frame-ancestors 'none'; "
            "base-uri 'self'"
        )
        if g.get("user") is not None or request.endpoint == "auth.login":
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
            response.headers["Pragma"] = "no-cache"
        return response

    @app.errorhandler(CSRFError)
    def handle_csrf_error(_error: CSRFError) -> object:
        log_security_event(
            "CSRF_FAILURE",
            "DENIED",
            f"CSRF token check failed on {request.method} {request.path}",
            commit=True,
        )
        if request.path == "/logout" and session.get("user_id") is None:
            flash("Your session had already ended. Please sign in again.", "info")
            return redirect(url_for("auth.login"))
        return (
            render_template(
                "error.html",
                status_code=400,
                title="Invalid or Expired Security Token",
                message="Your form session expired or failed CSRF verification. Please refresh the page and try again.",
            ),
            400,
        )

    @app.errorhandler(400)
    def handle_bad_request(_error: Exception) -> tuple[str, int]:
        return (
            render_template(
                "error.html",
                status_code=400,
                title="Bad Request",
                message="The submitted request could not be processed.",
            ),
            400,
        )

    @app.errorhandler(403)
    def handle_forbidden(_error: Exception) -> tuple[str, int]:
        log_security_event(
            "ACCESS_DENIED",
            "DENIED",
            f"Forbidden request blocked on {request.method} {request.path}",
            commit=True,
        )
        return (
            render_template(
                "error.html",
                status_code=403,
                title="Access Denied",
                message="You do not have permission to view or modify this resource.",
            ),
            403,
        )

    @app.errorhandler(404)
    def handle_not_found(_error: Exception) -> tuple[str, int]:
        return (
            render_template(
                "error.html",
                status_code=404,
                title="Page Not Found",
                message="The requested page or feedback item does not exist.",
            ),
            404,
        )

    @app.errorhandler(409)
    def handle_conflict(_error: Exception) -> tuple[str, int]:
        return (
            render_template(
                "error.html",
                status_code=409,
                title="Thread State Closed or Updated",
                message="This action is not permitted in the feedback item's current status. Please refresh and try again.",
            ),
            409,
        )

    @app.errorhandler(413)
    def handle_payload_too_large(_error: Exception) -> object:
        msg = "Uploaded files exceed the 5 MB total size limit."
        if request.headers.get("X-Requested-With") == "fetch":
            return jsonify({"ok": False, "errors": {"attachments": msg}}), 413
        return (
            render_template(
                "error.html",
                status_code=413,
                title="Upload Too Large",
                message=msg,
            ),
            413,
        )

    @app.errorhandler(500)
    def handle_server_error(_error: Exception) -> tuple[str, int]:
        return (
            render_template(
                "error.html",
                status_code=500,
                title="Unexpected Server Error",
                message="An unexpected error occurred. Please try again later.",
            ),
            500,
        )

    @app.cli.command("init-db")
    def init_db_command() -> None:
        """Apply SQL migrations and seed fictional demo accounts."""
        init_db_and_seed(app, hash_password)
        print("Database migrated and fictional demo data initialized.")

    @app.cli.command("reset-demo-db")
    def reset_demo_db_command() -> None:
        """Rebuild a fresh local database and reseed fictional demo data (non-production only)."""
        import os

        if os.environ.get("FLASK_ENV", "development").lower() == "production":
            raise RuntimeError("reset-demo-db is disabled when FLASK_ENV=production.")
        applied = reset_and_seed_db(app.config["DATABASE_PATH"], hash_password)
        print(f"Fresh database created (migrations: {', '.join(applied)}) with fictional demo data.")

    if not app.config.get("TESTING", False):
        init_db_and_seed(app, hash_password)

    return app
