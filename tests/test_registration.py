"""Tests for student self-registration with Group A / Group B cybersecurity cohort selection."""

from __future__ import annotations

from app.db import connect_sqlite
from tests.conftest import extract_csrf_token, login_as


def test_student_can_register_with_group_a_or_group_b_and_stays_cohort_isolated(app, client) -> None:
    login_page = client.get("/login")
    assert login_page.status_code == 200
    html = login_page.get_data(as_text=True)
    assert "Create Account" in html
    assert "MSc Cybersecurity Group A" in html
    assert "MSc Cybersecurity Group B" in html
    token = extract_csrf_token(html)

    # Register a new Group A student (creates account and redirects to /login for sign-in)
    reg_resp = client.post(
        "/register",
        data={
            "csrf_token": token,
            "full_name": "Jordan Patel",
            "email": "Jordan.Patel@nci-demo.example",
            "cohort": "MSc Cybersecurity Group A",
            "password": "CyberSecure!2026",
            "confirm_password": "CyberSecure!2026",
        },
        follow_redirects=False,
    )
    assert reg_resp.status_code == 302
    assert reg_resp.headers["Location"].endswith("/login")

    # User must still sign in explicitly (not auto-authenticated during registration)
    unauth_dash = client.get("/student/dashboard", follow_redirects=False)
    assert unauth_dash.status_code == 302
    assert unauth_dash.headers["Location"].endswith("/login")

    # Unregistered email cannot log in
    unknown_login = login_as(client, "unregistered.person@nci-demo.example", "CyberSecure!2026")
    assert unknown_login.status_code == 200
    assert "Invalid email or password." in unknown_login.get_data(as_text=True)

    # Sign in with the newly registered account
    signin = login_as(client, "jordan.patel@nci-demo.example", "CyberSecure!2026")
    assert signin.status_code == 302
    assert signin.headers["Location"].endswith("/student/dashboard")

    # Verify newly signed-in user sees Group A cohort and cannot access Group B tickets
    dash = client.get("/student/dashboard")
    assert dash.status_code == 200
    dash_html = dash.get_data(as_text=True)
    assert "Jordan Patel" in dash_html
    assert "MSc Cybersecurity Group A" in dash_html

    assert client.get("/rep/dashboard").status_code == 403
    assert client.get("/feedback/1").status_code == 403

    # Registered Group A student submits feedback and combined Admin sees & resolves it
    student_token = extract_csrf_token(dash_html)
    sub_resp = client.post(
        "/feedback/new",
        data={
            "csrf_token": student_token,
            "title": "Group A New Account Ticket",
            "category": "Lectures",
            "description": "Confirming newly registered Group A student ticket reaches combined admin.",
        },
        follow_redirects=False,
    )
    assert sub_resp.status_code == 302
    new_fid = int(sub_resp.headers["Location"].rstrip("/").split("/")[-1])

    client.post("/logout", data={"csrf_token": student_token})
    login_as(client, "niamh.gallagher@nci-demo.example", "RepDemo!2026")
    rep_dash_html = client.get("/rep/dashboard").get_data(as_text=True)
    assert "Group A New Account Ticket" in rep_dash_html
    assert "Group A" in rep_dash_html

    rep_token = extract_csrf_token(rep_dash_html)
    client.post(
        f"/rep/feedback/{new_fid}/respond",
        data={
            "csrf_token": rep_token,
            "message": "Received by combined Class Rep Admin.",
            "target_status": "Resolved",
        },
    )
    client.post("/logout", data={"csrf_token": rep_token})

    # Re-login as Jordan verifies status updated cleanly
    login_as(client, "jordan.patel@nci-demo.example", "CyberSecure!2026")
    detail_html = client.get(f"/feedback/{new_fid}").get_data(as_text=True)
    assert "Resolved" in detail_html
    assert "Received by combined Class Rep Admin." in detail_html
    student_dash = client.get("/student/dashboard").get_data(as_text=True)
    logout_token = extract_csrf_token(student_dash)
    logout_resp = client.post("/logout", data={"csrf_token": logout_token}, follow_redirects=False)
    assert logout_resp.status_code == 302
    assert logout_resp.headers["Location"].endswith("/login")

    # Verify persisted DB user has forced role='student' and normalized email
    conn = connect_sqlite(app.config["DATABASE_PATH"])
    try:
        user_row = conn.execute(
            "SELECT full_name, email, role, cohort, password_hash FROM users WHERE email = ?;",
            ("jordan.patel@nci-demo.example",),
        ).fetchone()
    finally:
        conn.close()

    assert user_row is not None
    assert user_row["full_name"] == "Jordan Patel"
    assert user_row["role"] == "student"
    assert user_row["cohort"] == "MSc Cybersecurity Group A"
    assert user_row["password_hash"].startswith("$argon2id$")


def test_registration_ignores_spoofed_role_and_validates_fields(app, client) -> None:
    token = extract_csrf_token(client.get("/register").get_data(as_text=True))

    # Invalid name, invalid email, invalid cohort, weak password, mismatched confirm
    bad = client.post(
        "/register",
        data={
            "csrf_token": token,
            "full_name": "X",
            "email": "invalid-email",
            "cohort": "MSc Cybersecurity Group Z",
            "password": "weak",
            "confirm_password": "different",
        },
    )
    assert bad.status_code == 400
    bad_html = bad.get_data(as_text=True)
    assert "Full name must be 2 to 80 letters" in bad_html
    assert "Enter a valid email address" in bad_html
    assert "Please select Group A or Group B" in bad_html
    assert "Must be between 8 and 128 characters." in bad_html
    assert "Credential confirmation does not match." in bad_html

    # Duplicate email returns 409
    dup = client.post(
        "/register",
        data={
            "csrf_token": token,
            "full_name": "Duplicate User",
            "email": "aoife.brennan@nci-demo.example",
            "cohort": "MSc Cybersecurity Group B",
            "password": "CyberSecure!2026",
            "confirm_password": "CyberSecure!2026",
        },
    )
    assert dup.status_code == 409
    assert "already exists" in dup.get_data(as_text=True)

    # Attempt privilege escalation by sending role='rep' in form payload
    spoof = client.post(
        "/register",
        data={
            "csrf_token": token,
            "full_name": "Role Escalation Test",
            "email": "role.test@nci-demo.example",
            "cohort": "MSc Cybersecurity Group B",
            "role": "rep",
            "password": "CyberSecure!2026",
            "confirm_password": "CyberSecure!2026",
        },
        follow_redirects=False,
    )
    assert spoof.status_code == 302
    assert spoof.headers["Location"].endswith("/login")

    spoof_signin = login_as(client, "role.test@nci-demo.example", "CyberSecure!2026")
    assert spoof_signin.status_code == 302
    assert spoof_signin.headers["Location"].endswith("/student/dashboard")
    assert client.get("/rep/dashboard").status_code == 403
