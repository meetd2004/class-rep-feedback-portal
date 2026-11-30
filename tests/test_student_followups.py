"""Tests for Stage 1 student follow-up replies on feedback under review."""

from __future__ import annotations

from app.db import connect_sqlite
from tests.conftest import extract_csrf_token, login_as


def _get_feedback_id(app, email: str, status: str) -> int:
    conn = connect_sqlite(app.config["DATABASE_PATH"])
    try:
        row = conn.execute(
            """
            SELECT f.id
            FROM feedback AS f
            JOIN users AS u ON u.id = f.author_id
            WHERE u.email = ? AND f.status = ?
            LIMIT 1;
            """,
            (email, status),
        ).fetchone()
    finally:
        conn.close()
    assert row is not None
    return int(row["id"])


def test_owner_can_reply_in_review_preserving_status_locks_and_chronology(app, client) -> None:
    new_fid = _get_feedback_id(app, "aoife.brennan@nci-demo.example", "New")
    in_review_fid = _get_feedback_id(app, "aoife.brennan@nci-demo.example", "In Review")

    # 1. Rep posts first response on a 'New' ticket -> still moves New -> In Review
    login_as(client, "niamh.gallagher@nci-demo.example", "RepDemo!2026")
    rep_detail = client.get(f"/rep/feedback/{new_fid}").get_data(as_text=True)
    rep_token = extract_csrf_token(rep_detail)
    first_rep_resp = client.post(
        f"/rep/feedback/{new_fid}/respond",
        data={
            "csrf_token": rep_token,
            "message": "Initial rep acknowledgement for the audio echo issue.",
        },
        follow_redirects=True,
    )
    assert first_rep_resp.status_code == 200
    assert "In Review" in first_rep_resp.get_data(as_text=True)
    client.post("/logout", data={"csrf_token": extract_csrf_token(first_rep_resp.get_data(as_text=True))})

    # 2. Owner student signs in and inspects existing In Review ticket (seeded rep reply displays)
    login_as(client, "aoife.brennan@nci-demo.example", "StudentDemo!2026")
    detail_resp = client.get(f"/feedback/{in_review_fid}")
    assert detail_resp.status_code == 200
    detail_html = detail_resp.get_data(as_text=True)
    assert "Class Rep" in detail_html
    assert "Thanks Aoife" in detail_html
    assert "Send Follow-Up Reply" in detail_html

    # 3. Validation rejects empty, whitespace-only, short, or oversized replies without storing
    token = extract_csrf_token(detail_html)
    for bad_msg in ("", "     \n\t  ", "Hi", "A" * 1501):
        bad_res = client.post(
            f"/feedback/{in_review_fid}/reply",
            data={"csrf_token": token, "message": bad_msg},
        )
        assert bad_res.status_code == 400
        assert "Response must be between 5 and 1500 characters." in bad_res.get_data(as_text=True)

    # 4. Owner posts valid follow-up reply (including HTML characters to verify escaping)
    followup_text = "Thanks Niamh—checking <script>alert('followup')</script> section 3 specifically."
    ok_res = client.post(
        f"/feedback/{in_review_fid}/reply",
        data={"csrf_token": token, "message": followup_text},
        follow_redirects=True,
    )
    assert ok_res.status_code == 200
    ok_html = ok_res.get_data(as_text=True)
    assert "Your follow-up reply has been added to the thread." in ok_html
    assert "Locked (In Review)" in ok_html
    assert "<script>alert('followup')</script>" not in ok_html
    assert "&lt;script&gt;alert(&#39;followup&#39;)&lt;/script&gt;" in ok_html

    # Verify chronological ordering (seeded rep message appears before student follow-up)
    rep_pos = ok_html.find("Thanks Aoife")
    stu_pos = ok_html.find("section 3 specifically.")
    assert 0 <= rep_pos < stu_pos
    assert "Student" in ok_html
    assert "Class Rep" in ok_html

    # Edit/delete remain locked after student follow-up reply
    assert client.get(f"/feedback/{in_review_fid}/edit").status_code == 403
    assert client.post(f"/feedback/{in_review_fid}/delete", data={"csrf_token": token}).status_code == 403

    # Live API exposes author_role cleanly
    live = client.get(f"/feedback/{in_review_fid}/live").get_json()
    assert live["status"] == "In Review"
    assert live["responses"][0]["author_role"] == "rep"
    assert live["responses"][-1]["author_role"] == "student"

    # Security audit logs must never store feedback or reply text
    conn = connect_sqlite(app.config["DATABASE_PATH"])
    try:
        logs = conn.execute("SELECT details FROM audit_logs;").fetchall()
    finally:
        conn.close()
    for row in logs:
        assert "section 3 specifically" not in row["details"]
        assert "Initial rep acknowledgement" not in row["details"]


def test_followup_access_control_csrf_and_status_restrictions(app, client) -> None:
    aoife_in_review = _get_feedback_id(app, "aoife.brennan@nci-demo.example", "In Review")
    aoife_new = _get_feedback_id(app, "aoife.brennan@nci-demo.example", "New")
    aoife_resolved = _get_feedback_id(app, "aoife.brennan@nci-demo.example", "Resolved")

    # 1. Owner cannot post a follow-up while status is still 'New'
    login_as(client, "aoife.brennan@nci-demo.example", "StudentDemo!2026")
    aoife_token = extract_csrf_token(client.get(f"/feedback/{aoife_new}").get_data(as_text=True))
    new_reply = client.post(
        f"/feedback/{aoife_new}/reply",
        data={"csrf_token": aoife_token, "message": "Trying to reply while ticket is still New."},
    )
    assert new_reply.status_code == 409

    # 2. Missing/invalid CSRF on valid In Review reply is rejected with 400
    no_csrf = client.post(
        f"/feedback/{aoife_in_review}/reply",
        data={"message": "Missing CSRF token reply attempt."},
    )
    assert no_csrf.status_code == 400

    bad_csrf = client.post(
        f"/feedback/{aoife_in_review}/reply",
        data={"csrf_token": "forged-token", "message": "Forged CSRF token reply attempt."},
    )
    assert bad_csrf.status_code == 400

    # 3. Owner cannot reply after ticket is Resolved
    resolved_reply = client.post(
        f"/feedback/{aoife_resolved}/reply",
        data={"csrf_token": aoife_token, "message": "Trying to reply on a resolved ticket."},
    )
    assert resolved_reply.status_code == 409
    client.post("/logout", data={"csrf_token": aoife_token})

    # 4. Same-cohort second student (Ciaran) is denied with 403
    login_as(client, "ciaran.byrne@nci-demo.example", "StudentDemo!2026")
    ciaran_token = extract_csrf_token(client.get("/student/dashboard").get_data(as_text=True))
    ciaran_reply = client.post(
        f"/feedback/{aoife_in_review}/reply",
        data={"csrf_token": ciaran_token, "message": "Other student trying to hijack thread."},
    )
    assert ciaran_reply.status_code == 403
    client.post("/logout", data={"csrf_token": ciaran_token})

    # 5. Cross-cohort student (Group A) is denied with 403
    login_as(client, "groupa.student@nci-demo.example", "StudentDemo!2026")
    groupa_token = extract_csrf_token(client.get("/student/dashboard").get_data(as_text=True))
    groupa_reply = client.post(
        f"/feedback/{aoife_in_review}/reply",
        data={"csrf_token": groupa_token, "message": "Cross-cohort student intrusion attempt."},
    )
    assert groupa_reply.status_code == 403
    client.post("/logout", data={"csrf_token": groupa_token})

    # 6. Rep cannot use student follow-up endpoint (403) and cannot post rep reply on Resolved ticket (409)
    login_as(client, "niamh.gallagher@nci-demo.example", "RepDemo!2026")
    rep_token = extract_csrf_token(client.get(f"/rep/feedback/{aoife_resolved}").get_data(as_text=True))
    rep_on_student_route = client.post(
        f"/feedback/{aoife_in_review}/reply",
        data={"csrf_token": rep_token, "message": "Rep calling student-only reply route."},
    )
    assert rep_on_student_route.status_code == 403

    rep_on_resolved = client.post(
        f"/rep/feedback/{aoife_resolved}/respond",
        data={"csrf_token": rep_token, "message": "Rep attempting reply after resolution."},
    )
    assert rep_on_resolved.status_code == 409

    # Verify zero unauthorized/post-resolution messages leaked into responses
    conn = connect_sqlite(app.config["DATABASE_PATH"])
    try:
        rows = conn.execute(
            "SELECT message FROM responses WHERE feedback_id = ?;",
            (aoife_resolved,),
        ).fetchall()
    finally:
        conn.close()
    for row in rows:
        assert "after resolution" not in row["message"]
        assert "on a resolved ticket" not in row["message"]
