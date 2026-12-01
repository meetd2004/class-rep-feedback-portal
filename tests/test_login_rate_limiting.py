"""Tests for Stage 2 persistent server-side login rate limiting."""

from __future__ import annotations

from pathlib import Path

from app import create_app, security
from app.config import TestConfig
from app.db import connect_sqlite, init_db_and_seed
from tests.conftest import extract_csrf_token


def _post_login(client, email: str, password: str, headers: dict[str, str] | None = None):
    token = extract_csrf_token(client.get("/login").get_data(as_text=True))
    return client.post(
        "/login",
        data={"csrf_token": token, "email": email, "password": password},
        headers=headers or {},
        follow_redirects=False,
    )


def test_email_ip_cooldown_retry_after_expiry_and_session_persistence(
    app, client, monkeypatch
) -> None:
    clock = {"now": 1_700_000_000.0}
    monkeypatch.setattr(security.time, "time", lambda: clock["now"])

    # Five failed attempts return generic error and trigger 5-minute cooldown on the 5th.
    for _ in range(5):
        resp = _post_login(client, "Aoife.Brennan@nci-demo.example", "WrongPass!99")
        assert resp.status_code == 200
        assert "Invalid email or password." in resp.get_data(as_text=True)

    # Confirm password verification is bypassed while cooldown is active.
    verify_calls = {"count": 0}
    orig_verify = security.verify_password

    def counting_verify(stored_hash: str, candidate: str) -> bool:
        verify_calls["count"] += 1
        return orig_verify(stored_hash, candidate)

    monkeypatch.setattr(security, "verify_password", counting_verify)

    clock["now"] += 10.0
    blocked = _post_login(client, "aoife.brennan@nci-demo.example", "StudentDemo!2026")
    assert blocked.status_code == 429
    assert blocked.headers.get("Retry-After") == "290"
    blocked_html = blocked.get_data(as_text=True)
    assert 'data-retry-after="290"' in blocked_html
    assert "04:50" in blocked_html
    assert verify_calls["count"] == 0

    # Changing browser session (new client) or spoofing X-Forwarded-For does not reset cooldown.
    fresh_client = app.test_client()
    spoofed = _post_login(
        fresh_client,
        "aoife.brennan@nci-demo.example",
        "StudentDemo!2026",
        headers={"X-Forwarded-For": "203.0.113.55"},
    )
    assert spoofed.status_code == 429
    assert spoofed.headers.get("Retry-After") == "290"
    assert verify_calls["count"] == 0

    # Advance simulated time past the 300-second cooldown -> valid sign-in succeeds cleanly.
    clock["now"] += 291.0
    allowed = _post_login(fresh_client, "aoife.brennan@nci-demo.example", "StudentDemo!2026")
    assert allowed.status_code == 302
    assert allowed.headers["Location"].endswith("/student/dashboard")
    assert verify_calls["count"] == 1

    # Verify audit logs recorded LOGIN_RATE_LIMITED without secrets/tokens/cookies.
    conn = connect_sqlite(app.config["DATABASE_PATH"])
    try:
        rows = conn.execute(
            "SELECT event_type, outcome, details FROM audit_logs WHERE event_type = 'LOGIN_RATE_LIMITED';"
        ).fetchall()
    finally:
        conn.close()
    assert len(rows) >= 2
    for row in rows:
        assert row["outcome"] == "DENIED"
        assert "WrongPass!99" not in row["details"]
        assert "StudentDemo!2026" not in row["details"]
        assert "crfp_session" not in row["details"]


def test_unknown_email_rate_limit_matches_known_email_and_preserves_dummy_hash(
    app, client, monkeypatch
) -> None:
    clock = {"now": 1_700_000_500.0}
    monkeypatch.setattr(security.time, "time", lambda: clock["now"])

    verify_calls = {"count": 0}
    orig_verify = security.verify_password

    def counting_verify(stored_hash: str, candidate: str) -> bool:
        verify_calls["count"] += 1
        return orig_verify(stored_hash, candidate)

    monkeypatch.setattr(security, "verify_password", counting_verify)

    for _ in range(5):
        resp = _post_login(client, "nobody.here@nci-demo.example", "WrongPass!99")
        assert resp.status_code == 200
        assert "Invalid email or password." in resp.get_data(as_text=True)

    # Dummy Argon2id verification ran once per allowed attempt before cooldown.
    assert verify_calls["count"] == 5

    clock["now"] += 5.0
    blocked = _post_login(client, "nobody.here@nci-demo.example", "WrongPass!99")
    assert blocked.status_code == 429
    assert blocked.headers.get("Retry-After") == "295"
    assert "Too many failed sign-in attempts" in blocked.get_data(as_text=True)
    assert verify_calls["count"] == 5

    # After expiry, unknown email accepts attempt again (running dummy verification).
    clock["now"] += 296.0
    after_expiry = _post_login(client, "nobody.here@nci-demo.example", "WrongPass!99")
    assert after_expiry.status_code == 200
    assert "Invalid email or password." in after_expiry.get_data(as_text=True)
    assert verify_calls["count"] == 6


def test_separate_per_ip_limit_covers_multiple_emails_and_survives_single_success(
    tmp_path: Path, monkeypatch
) -> None:
    clock = {"now": 1_700_001_000.0}
    monkeypatch.setattr(security.time, "time", lambda: clock["now"])

    db_file = tmp_path / "ip_limit.db"
    test_app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": TestConfig.SECRET_KEY,
            "DATABASE_PATH": str(db_file),
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
            "SESSION_COOKIE_SECURE": False,
            "WTF_CSRF_ENABLED": True,
            "LOGIN_RATE_LIMIT_MAX_ATTEMPTS": 5,
            "LOGIN_RATE_LIMIT_WINDOW_SECONDS": 300,
            "LOGIN_RATE_LIMIT_COOLDOWN_SECONDS": 300,
            "LOGIN_IP_RATE_LIMIT_MAX_ATTEMPTS": 6,
            "LOGIN_IP_RATE_LIMIT_WINDOW_SECONDS": 300,
            "LOGIN_IP_RATE_LIMIT_COOLDOWN_SECONDS": 180,
        }
    )
    init_db_and_seed(test_app, security.hash_password)
    c = test_app.test_client()

    # 3 failures on email A, 2 failures on email B (total IP failures = 5, below IP limit 6)
    for _ in range(3):
        assert _post_login(c, "spray.a@nci-demo.example", "WrongPass!99").status_code == 200
    for _ in range(2):
        assert _post_login(c, "aoife.brennan@nci-demo.example", "WrongPass!99").status_code == 200

    # Successful login for Aoife clears only email_ip for Aoife while preserving the IP counter (still 5).
    ok = _post_login(c, "aoife.brennan@nci-demo.example", "StudentDemo!2026")
    assert ok.status_code == 302
    logout_tok = extract_csrf_token(c.get("/student/dashboard").get_data(as_text=True))
    c.post("/logout", data={"csrf_token": logout_tok})

    # One more failure on email C reaches the per-IP threshold (6) and starts IP cooldown (180s).
    assert _post_login(c, "spray.c@nci-demo.example", "WrongPass!99").status_code == 200

    # Even a brand-new email from the same IP is now blocked with 429 + Retry-After.
    clock["now"] += 2.0
    ip_blocked = _post_login(c, "spray.d@nci-demo.example", "WrongPass!99")
    assert ip_blocked.status_code == 429
    assert ip_blocked.headers.get("Retry-After") == "178"

    # After per-IP cooldown expires, attempts are allowed again and stale buckets clean up.
    clock["now"] += 179.0
    after = _post_login(c, "aoife.brennan@nci-demo.example", "StudentDemo!2026")
    assert after.status_code == 302


def test_trusted_proxy_hops_controls_forwarded_client_ip(tmp_path: Path, monkeypatch) -> None:
    clock = {"now": 1_700_002_000.0}
    monkeypatch.setattr(security.time, "time", lambda: clock["now"])

    db_file = tmp_path / "proxy_limit.db"
    proxy_app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": TestConfig.SECRET_KEY,
            "DATABASE_PATH": str(db_file),
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
            "SESSION_COOKIE_SECURE": False,
            "WTF_CSRF_ENABLED": True,
            "LOGIN_RATE_LIMIT_MAX_ATTEMPTS": 2,
            "LOGIN_IP_RATE_LIMIT_MAX_ATTEMPTS": 10,
            "TRUST_PROXY_HOPS": 1,
        }
    )
    init_db_and_seed(proxy_app, security.hash_password)
    c = proxy_app.test_client()

    # Two failures from proxied client 198.51.100.10 lock out only that client IP.
    for _ in range(2):
        assert (
            _post_login(
                c,
                "aoife.brennan@nci-demo.example",
                "WrongPass!99",
                headers={"X-Forwarded-For": "198.51.100.10"},
            ).status_code
            == 200
        )

    assert (
        _post_login(
            c,
            "aoife.brennan@nci-demo.example",
            "StudentDemo!2026",
            headers={"X-Forwarded-For": "198.51.100.10"},
        ).status_code
        == 429
    )

    # A different legitimate proxied client IP is unaffected.
    other_client = _post_login(
        c,
        "aoife.brennan@nci-demo.example",
        "StudentDemo!2026",
        headers={"X-Forwarded-For": "198.51.100.22"},
    )
    assert other_client.status_code == 302
