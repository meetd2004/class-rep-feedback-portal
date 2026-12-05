"""Class rep workflow routes: filtered cohort queue, live sync API, responses, and status progression."""

from __future__ import annotations

import sqlite3
from typing import Any

from flask import Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template, request, url_for

from app.db import get_db, utc_now_iso
from app.routes import render_feedback_detail
from app.security import (
    get_authorized_feedback,
    log_security_event,
    role_required,
    validate_response_input,
    validate_status_transition,
)

rep_bp = Blueprint("rep", __name__, url_prefix="/rep")


def _escape_like(value: str) -> str:
    """Escape SQL LIKE wildcards so user search terms match literally."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def get_rep_queue_counts() -> dict[str, Any]:
    """Return status and category counts across all supported MSc Cybersecurity cohorts."""
    db = get_db()
    categories = current_app.config["ALLOWED_CATEGORIES"]
    cohorts = current_app.config["ALLOWED_COHORTS"]
    counts: dict[str, Any] = {
        "total": 0,
        "New": 0,
        "In Review": 0,
        "Resolved": 0,
        "categories": {cat: 0 for cat in categories},
        "cohorts": {coh: 0 for coh in cohorts},
    }

    status_rows = db.execute(
        "SELECT status, COUNT(*) AS cnt FROM feedback GROUP BY status;"
    ).fetchall()
    for row in status_rows:
        counts[row["status"]] = int(row["cnt"])
        counts["total"] += int(row["cnt"])

    cat_rows = db.execute(
        "SELECT category, COUNT(*) AS cnt FROM feedback GROUP BY category;"
    ).fetchall()
    for row in cat_rows:
        if row["category"] in counts["categories"]:
            counts["categories"][row["category"]] = int(row["cnt"])

    cohort_rows = db.execute(
        "SELECT cohort, COUNT(*) AS cnt FROM feedback GROUP BY cohort;"
    ).fetchall()
    for row in cohort_rows:
        if row["cohort"] in counts["cohorts"]:
            counts["cohorts"][row["cohort"]] = int(row["cnt"])

    user_row = db.execute("SELECT COUNT(*) AS cnt FROM users;").fetchone()
    counts["users_total"] = int(user_row["cnt"]) if user_row else 0

    return counts


def _parse_queue_filters() -> tuple[str, str, str, str]:
    """Read and allow-list validate cohort, category, status, and search query filters."""
    cohorts = current_app.config["ALLOWED_COHORTS"]
    categories = current_app.config["ALLOWED_CATEGORIES"]
    statuses = current_app.config["ALLOWED_STATUSES"]

    selected_cohort = request.args.get("cohort", "").strip()
    selected_category = request.args.get("category", "").strip()
    selected_status = request.args.get("status", "").strip()
    search_query = request.args.get("q", "").strip()[:80]

    if selected_cohort not in cohorts:
        selected_cohort = ""
    if selected_category not in categories:
        selected_category = ""
    if selected_status not in statuses:
        selected_status = ""

    return selected_cohort, selected_category, selected_status, search_query


def _fetch_queue_submissions(
    selected_cohort: str,
    selected_category: str,
    selected_status: str,
    search_query: str,
) -> list[sqlite3.Row]:
    """Fetch filtered feedback rows across all cohorts using parameterised SQL."""
    like_pattern = f"%{_escape_like(search_query.lower())}%" if search_query else ""
    db = get_db()
    return db.execute(
        """
        SELECT
            f.id,
            f.cohort,
            f.title,
            f.category,
            f.status,
            f.created_at,
            f.updated_at,
            u.full_name AS author_name,
            (SELECT COUNT(*) FROM responses AS r WHERE r.feedback_id = f.id) AS response_count,
            (SELECT COUNT(*) FROM attachments AS a WHERE a.feedback_id = f.id) AS attachment_count
        FROM feedback AS f
        JOIN users AS u ON u.id = f.author_id
        WHERE (? = '' OR f.cohort = ?)
          AND (? = '' OR f.category = ?)
          AND (? = '' OR f.status = ?)
          AND (
              ? = ''
              OR lower(f.title) LIKE ? ESCAPE '\\'
              OR lower(f.description) LIKE ? ESCAPE '\\'
              OR lower(u.full_name) LIKE ? ESCAPE '\\'
          )
        ORDER BY
            CASE f.status
                WHEN 'New' THEN 1
                WHEN 'In Review' THEN 2
                ELSE 3
            END,
            f.id DESC;
        """,
        (
            selected_cohort,
            selected_cohort,
            selected_category,
            selected_category,
            selected_status,
            selected_status,
            search_query,
            like_pattern,
            like_pattern,
            like_pattern,
        ),
    ).fetchall()


@rep_bp.route("/dashboard")
@role_required("rep")
def dashboard() -> str:
    """Display all feedback across Group A & B with safe filters and search."""
    cohorts = current_app.config["ALLOWED_COHORTS"]
    categories = current_app.config["ALLOWED_CATEGORIES"]
    statuses = current_app.config["ALLOWED_STATUSES"]
    selected_cohort, selected_category, selected_status, search_query = _parse_queue_filters()

    counts = get_rep_queue_counts()
    submissions = _fetch_queue_submissions(
        selected_cohort, selected_category, selected_status, search_query
    )
    latest_row = get_db().execute("SELECT COALESCE(MAX(id), 0) AS max_id FROM feedback;").fetchone()
    latest_ticket_id = int(latest_row["max_id"]) if latest_row else 0

    return render_template(
        "rep_dashboard.html",
        submissions=submissions,
        cohorts=cohorts,
        categories=categories,
        statuses=statuses,
        selected_cohort=selected_cohort,
        selected_category=selected_category,
        selected_status=selected_status,
        search_query=search_query,
        counts=counts,
        latest_ticket_id=latest_ticket_id,
    )


@rep_bp.route("/api/queue-summary")
@role_required("rep")
def queue_summary_api() -> object:
    """Return live ticket counts and filtered queue items across all cohorts."""
    selected_cohort, selected_category, selected_status, search_query = _parse_queue_filters()
    counts = get_rep_queue_counts()
    submissions = _fetch_queue_submissions(
        selected_cohort, selected_category, selected_status, search_query
    )

    db = get_db()
    latest_row = db.execute(
        """
        SELECT f.id, f.cohort, f.title, f.category, f.status, u.full_name AS author_name
        FROM feedback AS f
        JOIN users AS u ON u.id = f.author_id
        ORDER BY f.id DESC
        LIMIT 1;
        """
    ).fetchone()

    tickets = [
        {
            "id": int(row["id"]),
            "cohort": row["cohort"],
            "title": row["title"],
            "author_name": row["author_name"],
            "category": row["category"],
            "status": row["status"],
            "response_count": int(row["response_count"]),
            "attachment_count": int(row["attachment_count"]),
            "updated_at": row["updated_at"],
            "detail_url": url_for("rep.view_feedback", feedback_id=row["id"]),
            "status_url": url_for("rep.update_status", feedback_id=row["id"]),
        }
        for row in submissions
    ]

    return jsonify(
        {
            "counts": counts,
            "latest_ticket": {
                "id": int(latest_row["id"]),
                "cohort": latest_row["cohort"],
                "title": latest_row["title"],
                "category": latest_row["category"],
                "status": latest_row["status"],
                "author_name": latest_row["author_name"],
                "detail_url": url_for("rep.view_feedback", feedback_id=latest_row["id"]),
            }
            if latest_row
            else None,
            "tickets": tickets,
        }
    )


@rep_bp.route("/feedback/<int:feedback_id>")
@role_required("rep")
def view_feedback(feedback_id: int) -> str:
    """Admin-side detail view for reviewing and responding to a cohort submission."""
    return render_feedback_detail(feedback_id, require_rep_cohort=True)


@rep_bp.route("/feedback/<int:feedback_id>/respond", methods=["POST"])
@role_required("rep")
def add_response(feedback_id: int) -> object:
    """Post an official class rep response and optionally advance submission status."""
    feedback = get_authorized_feedback(feedback_id, g.user, require_rep_cohort=True)
    if feedback["status"] == "Resolved":
        log_security_event(
            "REPLY_STATE_REJECTED",
            "DENIED",
            f"Rep reply rejected because ticket #{feedback_id} is Resolved.",
            actor=g.user,
            target_type="feedback",
            target_id=feedback_id,
            commit=True,
        )
        abort(409)

    cleaned_message, error = validate_response_input(request.form.get("message", ""))

    if error is not None:
        flash(error, "danger")
        return redirect(url_for("rep.view_feedback", feedback_id=feedback_id))

    requested_status = request.form.get("target_status", "").strip()
    if requested_status:
        if requested_status == feedback["status"] and feedback["status"] != "New":
            new_status = feedback["status"]
        else:
            status_error = validate_status_transition(feedback["status"], requested_status)
            if status_error is not None:
                flash(status_error, "danger")
                return redirect(url_for("rep.view_feedback", feedback_id=feedback_id))
            new_status = requested_status
    else:
        # Automatically move 'New' -> 'In Review' once a rep responds so the item is locked from student edits/deletion.
        new_status = "In Review" if feedback["status"] == "New" else feedback["status"]

    now = utc_now_iso()
    db = get_db()
    insert_cursor = db.execute(
        """
        INSERT INTO responses (feedback_id, rep_id, author_role, message, created_at)
        SELECT ?, ?, 'rep', ?, ?
        FROM feedback
        WHERE id = ? AND status = ? AND status IN ('New', 'In Review');
        """,
        (feedback_id, g.user["id"], cleaned_message, now, feedback_id, feedback["status"]),
    )
    if insert_cursor.rowcount == 0:
        db.rollback()
        abort(409)

    cursor = db.execute(
        "UPDATE feedback SET status = ?, updated_at = ? WHERE id = ? AND status = ?;",
        (new_status, now, feedback_id, feedback["status"]),
    )
    if cursor.rowcount == 0:
        db.rollback()
        abort(409)
    log_security_event(
        "REP_RESPONSE_POSTED",
        "SUCCESS",
        f"Published rep response on ticket #{feedback_id} ({feedback['status']} -> {new_status}).",
        actor=g.user,
        target_type="feedback",
        target_id=feedback_id,
    )
    db.commit()

    if new_status != feedback["status"]:
        flash(
            f"Response posted to {feedback['author_name']} and status updated to {new_status}.",
            "success",
        )
    else:
        flash(f"Response posted to {feedback['author_name']}.", "success")

    return redirect(url_for("rep.view_feedback", feedback_id=feedback_id))


@rep_bp.route("/feedback/<int:feedback_id>/status", methods=["POST"])
@role_required("rep")
def update_status(feedback_id: int) -> object:
    """Advance feedback status along the allowed workflow (New -> In Review -> Resolved)."""
    feedback = get_authorized_feedback(feedback_id, g.user, require_rep_cohort=True)
    target_status = request.form.get("status", "").strip()

    error = validate_status_transition(feedback["status"], target_status)
    if error is not None:
        flash(error, "danger")
        return redirect(url_for("rep.view_feedback", feedback_id=feedback_id))

    db = get_db()
    cursor = db.execute(
        "UPDATE feedback SET status = ?, updated_at = ? WHERE id = ? AND status = ?;",
        (target_status, utc_now_iso(), feedback_id, feedback["status"]),
    )
    if cursor.rowcount == 0:
        db.rollback()
        abort(409)
    log_security_event(
        "REP_STATUS_CHANGED",
        "SUCCESS",
        f"Updated ticket #{feedback_id} status from {feedback['status']} to {target_status}.",
        actor=g.user,
        target_type="feedback",
        target_id=feedback_id,
    )
    db.commit()

    flash(f"Submission status updated to {target_status}.", "success")
    if request.form.get("next") == "dashboard":
        return redirect(url_for("rep.dashboard"))
    return redirect(url_for("rep.view_feedback", feedback_id=feedback_id))


@rep_bp.route("/audit-log")
@role_required("rep")
def audit_log() -> str:
    """View append-only security and triage audit events across all portal cohorts."""
    selected_outcome = request.args.get("outcome", "").strip().upper()
    if selected_outcome not in {"SUCCESS", "DENIED"}:
        selected_outcome = ""

    selected_event = request.args.get("event_type", "").strip().upper()[:40]
    if selected_event and not selected_event.replace("_", "").isalnum():
        selected_event = ""

    db = get_db()
    logs = db.execute(
        """
        SELECT id, event_type, outcome, actor_email, actor_role, cohort,
               target_type, target_id, ip_address, details, created_at
        FROM audit_logs
        WHERE (? = '' OR outcome = ?)
          AND (? = '' OR event_type = ?)
        ORDER BY id DESC
        LIMIT 150;
        """,
        (selected_outcome, selected_outcome, selected_event, selected_event),
    ).fetchall()

    event_types = [
        str(row["event_type"])
        for row in db.execute(
            """
            SELECT DISTINCT event_type
            FROM audit_logs
            ORDER BY event_type ASC;
            """
        ).fetchall()
    ]

    summary_rows = db.execute(
        """
        SELECT outcome, COUNT(*) AS cnt
        FROM audit_logs
        GROUP BY outcome;
        """
    ).fetchall()
    counts = {"total": 0, "SUCCESS": 0, "DENIED": 0}
    for row in summary_rows:
        counts[str(row["outcome"])] = int(row["cnt"])
        counts["total"] += int(row["cnt"])

    return render_template(
        "rep_audit_log.html",
        logs=logs,
        counts=counts,
        event_types=event_types,
        selected_outcome=selected_outcome,
        selected_event=selected_event,
    )


@rep_bp.route("/users")
@role_required("rep")
def users_directory() -> str:
    """Display registered user totals and non-sensitive directory details for Class Rep Admins."""
    allowed_cohorts = current_app.config["ALLOWED_COHORTS"]
    selected_role = request.args.get("role", "").strip().lower()
    if selected_role not in {"student", "rep"}:
        selected_role = ""

    selected_cohort = request.args.get("cohort", "").strip()
    if selected_cohort not in allowed_cohorts:
        selected_cohort = ""

    search_query = request.args.get("q", "").strip()[:80]
    like_pattern = f"%{_escape_like(search_query.lower())}%" if search_query else ""

    db = get_db()
    users = db.execute(
        """
        SELECT
            u.id,
            u.full_name,
            u.email,
            u.role,
            u.cohort,
            u.created_at,
            (SELECT COUNT(*) FROM feedback AS f WHERE f.author_id = u.id) AS ticket_count
        FROM users AS u
        WHERE (? = '' OR u.role = ?)
          AND (? = '' OR u.cohort = ?)
          AND (
              ? = ''
              OR lower(u.full_name) LIKE ? ESCAPE '\\'
              OR lower(u.email) LIKE ? ESCAPE '\\'
          )
        ORDER BY
            CASE u.role WHEN 'rep' THEN 0 ELSE 1 END,
            u.id ASC;
        """,
        (
            selected_role,
            selected_role,
            selected_cohort,
            selected_cohort,
            search_query,
            like_pattern,
            like_pattern,
        ),
    ).fetchall()

    role_rows = db.execute(
        "SELECT role, COUNT(*) AS cnt FROM users GROUP BY role;"
    ).fetchall()
    cohort_rows = db.execute(
        "SELECT cohort, COUNT(*) AS cnt FROM users WHERE role = 'student' GROUP BY cohort;"
    ).fetchall()

    counts: dict[str, Any] = {
        "total": 0,
        "student": 0,
        "rep": 0,
        "cohorts": {coh: 0 for coh in allowed_cohorts},
    }
    for row in role_rows:
        role_name = str(row["role"])
        cnt = int(row["cnt"])
        if role_name in {"student", "rep"}:
            counts[role_name] = cnt
        counts["total"] += cnt

    for row in cohort_rows:
        coh_name = str(row["cohort"])
        if coh_name in counts["cohorts"]:
            counts["cohorts"][coh_name] = int(row["cnt"])

    return render_template(
        "rep_users.html",
        users=users,
        counts=counts,
        cohorts=allowed_cohorts,
        selected_role=selected_role,
        selected_cohort=selected_cohort,
        search_query=search_query,
    )
