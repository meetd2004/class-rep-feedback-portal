"""Tests for persistent security audit logging and the rep Security Audit Log view."""

from __future__ import annotations

import io

from app.db import connect_sqlite
from tests.conftest import extract_csrf_token, login_as


def test_security_events_are_persisted_and_visible_to_cohort_rep(app, client) -> None:
    # 1. Failed login + forged CSRF attempt
    token = extract_csrf_token(client.get("/login").get_data(as_text=True))
    client.post(
        "/login",
        data={
            "csrf_token": token,
            "email": "aoife.brennan@nci-demo.example",
            "password": "WrongPassword123!",
        },
    )
    client.post(
        "/login",
        data={"email": "aoife.brennan@nci-demo.example", "password": "StudentDemo!2026"},
    )

    # 2. Student signs in, triggers an invalid upload rejection, then creates a valid ticket
    login_as(client, "aoife.brennan@nci-demo.example", "StudentDemo!2026")
    form_token = extract_csrf_token(client.get("/feedback/new").get_data(as_text=True))

    bad_upload = client.post(
        "/feedback/new",
        data={
            "csrf_token": form_token,
            "title": "Blocked Script Attachment",
            "category": "IT & Systems",
            "description": "Attempting to upload an unsupported binary script file.",
            "attachments": (io.BytesIO(b"#!/bin/sh\necho bad"), "payload.sh"),
        },
        content_type="multipart/form-data",
    )
    assert bad_upload.status_code == 200

    valid_create = client.post(
        "/feedback/new",
        data={
            "csrf_token": form_token,
            "title": "Audited Portal Ticket",
            "category": "Lectures",
            "description": "Confirming audit trail records ticket creation accurately.",
        },
        follow_redirects=True,
    )
    assert valid_create.status_code == 200

    # Logout and sign in as Ciaran to trigger an ACCESS_DENIED IDOR event
    logout_token = extract_csrf_token(valid_create.get_data(as_text=True))
    client.post("/logout", data={"csrf_token": logout_token})

    login_as(client, "ciaran.byrne@nci-demo.example", "StudentDemo!2026")
    assert client.get("/rep/dashboard").status_code == 403
    ciaran_token = extract_csrf_token(client.get("/student/dashboard").get_data(as_text=True))
    client.post("/logout", data={"csrf_token": ciaran_token})

    # 3. Sign in as Group B rep and inspect audit log
    login_as(client, "niamh.gallagher@nci-demo.example", "RepDemo!2026")
    audit_page = client.get("/rep/audit-log")
    assert audit_page.status_code == 200
    html = audit_page.get_data(as_text=True)

    assert "LOGIN_FAILED" in html
    assert "CSRF_FAILURE" in html
    assert "ATTACHMENT_REJECTED" in html
    assert "FEEDBACK_CREATED" in html
    assert "ACCESS_DENIED" in html
    assert "LOGIN_SUCCESS" in html
    # Secrets must never appear in audit logs
    assert "WrongPassword123!" not in html
    assert "StudentDemo!2026" not in html

    # Filter by DENIED outcome only
    denied_page = client.get("/rep/audit-log?outcome=DENIED")
    assert denied_page.status_code == 200
    denied_html = denied_page.get_data(as_text=True)
    assert '<code class="audit-event-code">ACCESS_DENIED</code>' in denied_html
    assert '<code class="audit-event-code">FEEDBACK_CREATED</code>' not in denied_html
    assert "Submitted ticket in Lectures" not in denied_html

    # Verify DB rows match expected cohort scoping and structure
    conn = connect_sqlite(app.config["DATABASE_PATH"])
    try:
        rows = conn.execute(
            "SELECT event_type, outcome, details FROM audit_logs ORDER BY id ASC;"
        ).fetchall()
    finally:
        conn.close()

    event_types = {row["event_type"] for row in rows}
    assert {"LOGIN_FAILED", "CSRF_FAILURE", "ATTACHMENT_REJECTED", "FEEDBACK_CREATED", "ACCESS_DENIED", "LOGOUT"}.issubset(
        event_types
    )
