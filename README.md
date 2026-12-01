# Class Rep Feedback Portal (RepDesk · MSc Cybersecurity)

## 1. Project Title and Overview

**Class Rep Feedback Portal (RepDesk)** is a role-based, security-focused web application built for **MSc Cybersecurity (Group A & Group B)**. Students can self-register into their cybersecurity cohort, submit private structured feedback (with optional validated file/image attachments), manage `New` submissions with full CRUD controls, exchange follow-up replies with their class representative while under review, and track progress from `New` to `In Review` to `Resolved`. A combined Class Rep Admin console triages tickets across both cohorts, publishes official responses, updates statuses, and inspects the security audit log.

The application implements defense-in-depth across database, backend, templates, sessions, and HTTP headers: Argon2id password hashing, persistent SQLite login rate limiting with live `MM:SS` cooldown countdown, Flask-WTF CSRF protection, strict Jinja2 auto-escaping, parameterised SQLite queries, User-Agent session binding, and server-side RBAC/ownership/status guards.

### Stack
- **Python 3.12**, **Flask 3.1.3**, **SQLite 3** (`PRAGMA foreign_keys = ON`), **Jinja2**, **Flask-WTF (`CSRFProtect`)**, **argon2-cffi (`PasswordHasher`)**, **Werkzeug (`ProxyFix`)**, **pytest**, and **Bandit**.

### Role Matrix

| Capability / Route Scope | Unauthenticated | Student (Own Cohort) | Class Rep Admin (Group A & Group B) |
| :--- | :--- | :--- | :--- |
| Register (`GET/POST /register`) | Allowed (`role='student'` enforced server-side) | Redirected to dashboard | Redirected to dashboard |
| Sign in (`POST /login`) & Sign out (`POST /logout`) | Throttled sign-in + CSRF sign-out | Allowed (`POST /logout` + CSRF) | Allowed (`POST /logout` + CSRF) |
| Account profile & password change (`/account`, `/account/password`) | Denied (redirect to login) | Allowed (complexity rules enforced) | Allowed (complexity rules enforced) |
| Create feedback (`New`) & upload attachments | Denied (redirect to login) | Allowed | Denied (`403`) |
| View submission, thread & attachments | Denied (redirect to login) | Own submissions only (`403` on others) | All Group A & Group B submissions |
| Edit / Delete submission | Denied | Own submissions while `New` (`403` once `In Review`/`Resolved`) | Denied (`403`) |
| Student follow-up reply (`POST /feedback/<id>/reply`) | Denied | Own submissions while `In Review` (`409` when `New`/`Resolved`; `403` on others) | Denied (`403`) |
| Class Rep response (`POST /rep/feedback/<id>/respond`) | Denied | Denied (`403`) | Allowed while `New` or `In Review` (`New` → `In Review` by default; `409` when `Resolved`) |
| Change status (`New` → `In Review` → `Resolved`) | Denied | Denied (`403`) | Allowed |
| Security Audit Log (`/rep/audit-log`) | Denied | Denied (`403`) | Allowed |

---

## 2. Core Features & Security Controls

### Feedback CRUD, Attachments & Live Threading
- **Student Registration & Cohort Isolation (`POST /register`):** Self-registration accepts full name, email, MSc Cybersecurity cohort (`MSc Cybersecurity Group A` or `Group B`), and a strong password, enforcing `role='student'` server-side and redirecting back to `/login` for credential sign-in.
- **Feedback CRUD (`New` → `In Review` → `Resolved`):**
  - **`New`:** Students can create (`POST /feedback/new`), read, edit (`GET/POST /feedback/<id>/edit`), and delete (`POST /feedback/<id>/delete`, with confirmation modal and `ON DELETE CASCADE`) their own tickets.
  - **`In Review`:** First official Class Rep response moves `New` → `In Review` and locks edits/deletion. Both the owning student (`POST /feedback/<id>/reply`) and Class Rep (`POST /rep/feedback/<id>/respond`) can reply chronologically in the shared thread with `Student` and `Class Rep` role badges. Student follow-ups preserve status (`In Review`) and keep submission edits/deletes locked.
  - **`Resolved`:** Thread stays readable to authorized users, and new replies from either role are rejected (`HTTP 409`) via atomic write-time SQLite checks so concurrent resolution cannot leave orphaned replies.
- **Validated File & Image Attachments:** Up to 3 attachments per ticket (5 MB total request limit) allow-listed to `.png`, `.jpg`, `.jpeg`, `.gif`, `.webp`, `.pdf`, and `.txt`, verified via magic bytes, stored outside `static/` with randomized filenames, and served through authorized `GET /attachments/<id>`.
- **Live Sync UI:** CSP-compliant polling updates student dashboards, ticket detail threads, and the combined Group A / Group B Class Rep queue without inline scripts or styles.

### Persistent Server-Side Login Rate Limiting
- Backed by SQLite (`login_rate_limits` table via `migrations/005_login_rate_limits.sql`) so clearing cookies, switching browser sessions, or restarting the server does not reset active counters or cooldowns.
- **Two independent scopes:**
  1. **`email_ip` (`<client_ip>|<normalized_email>`):** Default **5** failed attempts within **300 seconds (5 minutes)**. The 5th failure starts a **300-second cooldown**; subsequent attempts during cooldown return **HTTP 429** with a `Retry-After` response header and render a live `MM:SS` countdown timer on `/login`. Cleared upon successful sign-in.
  2. **`ip` (`<client_ip>`):** Higher independent per-IP limit (default **20** failures within **300 seconds**, **300-second** cooldown) to defend against password spraying across multiple emails. Preserved across individual successful logins.
- Rate limits run **before** Argon2id verification; unknown emails follow the exact same thresholds, generic messages, `Retry-After` header, and dummy Argon2id verification when allowed.
- Client IP comes strictly from `request.remote_addr`, trusting `X-Forwarded-For` only when `TRUST_PROXY_HOPS > 0` activates Werkzeug `ProxyFix`. *(Note: Client-side login validation stops passwords shorter than 8 characters before submission, so server failure counters track 8+ character invalid submissions.)*

### Session, Password, Header & Audit Hardening
- **Argon2id & Complexity Policy:** Passwords hashed with `argon2-cffi` (`time_cost=2, memory_cost=65536`); registration and `/account/password` enforce 8–128 characters with uppercase, lowercase, a digit, and a symbol.
- **Session Hardening:** `HttpOnly`, `SameSite=Lax`, configurable `Secure`, CSRF protection (`Flask-WTF`), `User-Agent` SHA-256 fingerprint binding (`ua_hash`), 30-minute idle timeout, and 4-hour absolute session cap.
- **HTTP Security Headers:** `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy`, `Cross-Origin-Opener-Policy: same-origin`, `Cross-Origin-Resource-Policy: same-origin`, strict `Content-Security-Policy` (`script-src 'self'`, `style-src 'self'`, `object-src 'none'`), and `Cache-Control: no-store` on authenticated/login pages.
- **Append-Only Security Audit Log (`/rep/audit-log`):** Records `SUCCESS`/`DENIED` events (`LOGIN_SUCCESS`, `LOGIN_FAILED`, `LOGIN_RATE_LIMITED`, `CSRF_FAILURE`, `ACCESS_DENIED`, `ATTACHMENT_REJECTED`, `STUDENT_FOLLOWUP_POSTED`, `REP_RESPONSE_POSTED`, etc.) without ever storing passwords, CSRF tokens, cookies, or feedback/reply text.

### Rate-Limit Environment Settings (`.env` / `Config`)

| Setting | Default | Purpose |
| :--- | :--- | :--- |
| `LOGIN_RATE_LIMIT_MAX_ATTEMPTS` | `5` | Failed attempts allowed per `email_ip` within window |
| `LOGIN_RATE_LIMIT_WINDOW_SECONDS` | `300` | Sliding failure window (seconds) for `email_ip` |
| `LOGIN_RATE_LIMIT_COOLDOWN_SECONDS` | `300` | Cooldown duration (seconds) after `email_ip` threshold |
| `LOGIN_IP_RATE_LIMIT_MAX_ATTEMPTS` | `20` | Failed attempts allowed per `ip` across all emails |
| `LOGIN_IP_RATE_LIMIT_WINDOW_SECONDS` | `300` | Sliding failure window (seconds) for `ip` |
| `LOGIN_IP_RATE_LIMIT_COOLDOWN_SECONDS` | `300` | Cooldown duration (seconds) after `ip` threshold |
| `TRUST_PROXY_HOPS` | `0` | Number of trusted reverse proxies (`0` ignores `X-Forwarded-For`) |

---

## 3. Project Structure

```text
Class_Rep_Feedback/
├── .env.example                      # Sample env vars (SECRET_KEY, rate limits, proxy hops)
├── .gitignore                        # Excludes .venv, instance/*.db, .env, caches
├── README.md
├── requirements.txt                  # Pinned dependencies (Flask, Flask-WTF, argon2-cffi, pytest, Bandit)
├── run.py                            # Local WSGI entry point (127.0.0.1:5000, debug=False)
├── docs/
│   └── DESIGN_AND_THREAT_MODEL.md    # ERD, DFD with trust boundaries, misuse cases & SR traceability
├── migrations/
│   ├── 001_initial_schema.sql        # Users, feedback, responses, indexes, CHECK & FK constraints
│   ├── 002_attachments.sql           # Attachment metadata table
│   ├── 003_audit_logs.sql            # Append-only security audit log table
│   ├── 004_student_followups.sql     # Explicit author_role ('student' | 'rep') on responses
│   └── 005_login_rate_limits.sql     # Persistent email+IP and per-IP rate-limit buckets
├── app/
│   ├── __init__.py                   # App factory, ProxyFix, CSRFProtect, security headers, error handlers
│   ├── config.py                     # Configuration, domain allow-lists, and rate-limit settings
│   ├── db.py                         # Parameterised SQLite connection helper, migrations, fictional seeds
│   ├── models.py                     # Frozen dataclasses for domain entities
│   ├── security.py                   # Argon2id, SQLite throttling, UA-bound sessions, RBAC, validators
│   ├── routes/
│   │   ├── __init__.py               # Blueprint registration & shared detail view loader
│   │   ├── auth.py                   # /, /login, /register, /account, /account/password, /logout
│   │   ├── student.py                # Student dashboard, live API, CRUD, follow-up replies, attachments
│   │   └── rep.py                    # Combined Group A/B queue, live API, replies, status, /rep/audit-log
│   ├── templates/                    # Jinja2 auto-escaped templates (9 views)
│   └── static/                       # CSS, CSP-safe app.js, vendored lottie_light.min.js
└── tests/
    ├── conftest.py                   # Isolated temp SQLite fixtures & CSRF helpers
    ├── test_access_control.py        # Auth redirects, IDOR checks, RBAC, cohort isolation
    ├── test_attachments.py           # File/image uploads, magic-byte validation, cleanup
    ├── test_audit_logging.py         # Audit event persistence, filtering & secret exclusion
    ├── test_auth_and_csrf.py         # Argon2id, headers, CSRF, UA binding, timeouts, validation
    ├── test_database_schema.py       # Fresh migrations (001–005), CHECK constraints, demo reset
    ├── test_login_rate_limiting.py   # Thresholds, 429 + Retry-After, expiry, IP limit, ProxyFix
    ├── test_registration.py          # Group A/B registration, role spoof immunity, duplicate 409
    ├── test_rep_workflow.py          # Rep queue filters, triage, XSS escaping & SQLi resilience
    ├── test_student_crud.py          # CRUD lifecycle, validation, status locks, cascade deletion
    └── test_student_followups.py     # Student In Review replies, chronology, 403/400/409 enforcement
```

---

## 4. Setup and Installation Instructions

### Prerequisites
- Python **3.12+**

### Local Setup (Windows PowerShell)
1. **Open the repository directory and activate `.venv`:**
   ```powershell
   cd c:\Class_Rep_Feedback
   .\.venv\Scripts\Activate.ps1
   ```
   *(For a fresh environment: `python -m venv .venv` then `.\.venv\Scripts\pip.exe install -r requirements.txt`.)*
2. **Optional environment overrides:**
   Copy `.env.example` to `.env` to set `SECRET_KEY`, rate-limit bounds, or `TRUST_PROXY_HOPS`.
3. **Run the application:**
   ```powershell
   .\.venv\Scripts\python.exe run.py
   ```
   On startup, the app automatically applies all SQL migrations (`001_initial_schema.sql` through `005_login_rate_limits.sql`) to `instance/feedback_portal.db` and seeds the fictional accounts if empty.
   *(Manual CLI commands: `.\.venv\Scripts\flask.exe --app run init-db` or `.\.venv\Scripts\flask.exe --app run reset-demo-db`.)*
4. Open `http://127.0.0.1:5000` in your browser.

---

## 5. Fictional Accounts & CA2 Demo Walkthrough

| Name | Email | Password | Role | Cohort |
| :--- | :--- | :--- | :--- | :--- |
| Aoife Brennan | `aoife.brennan@nci-demo.example` | `StudentDemo!2026` | Student | MSc Cybersecurity Group B |
| Ciaran Byrne | `ciaran.byrne@nci-demo.example` | `StudentDemo!2026` | Student | MSc Cybersecurity Group B |
| Niamh Gallagher | `niamh.gallagher@nci-demo.example` | `RepDemo!2026` | Class Rep Admin | MSc Cybersecurity (Group A & Group B) |

### Short CA2 Walkthrough
1. **Student creates ticket & Class Rep moves to `In Review`:** Sign in as Aoife, submit a `New` feedback item (or open an existing `New` one), confirm Edit/Delete work while `New`, then sign in as Niamh and post the first official reply (`New` → `In Review`).
2. **Student follow-up conversation & `Resolved` lock:** Sign back in as Aoife, open the `In Review` ticket, post a follow-up reply (confirming `Student` and `Class Rep` labels appear chronologically and Edit/Delete stay locked). Sign in as Niamh, read the student follow-up, post a final reply with status `Resolved`, and confirm neither student nor rep can post new replies (`409`).
3. **Thread privacy check:** Sign in as Ciaran (`ciaran.byrne@nci-demo.example`) and attempt to navigate directly to Aoife's ticket URL (`/feedback/<id>`) or post a reply — verify **HTTP 403 Access Denied**.
4. **Login rate-limit cooldown & live timer:** Sign out, submit **5 wrong passwords** (8+ characters, e.g. `WrongPass123!`) for `aoife.brennan@nci-demo.example`, and on the **6th attempt** observe **HTTP 429** with the live `MM:SS` countdown timer and `Retry-After` response header — even if submitting the valid password or opening a fresh private browser window during the 5-minute cooldown. Sign in as Niamh to inspect `LOGIN_RATE_LIMITED`, `STUDENT_FOLLOWUP_POSTED`, and `ACCESS_DENIED` entries in `/rep/audit-log`.

---

## 6. Verification

Run the automated test suite and static security scan:
```powershell
.\.venv\Scripts\python.exe -m pytest -v
.\.venv\Scripts\bandit.exe -r app run.py
```

- **Latest Verified `pytest` Result:** **55 passed** across 10 test modules (auth/CSRF, schema/migrations 001–005, CRUD, attachments, access control, rep workflow, student registration, student follow-ups, login rate limiting, and audit logging).
- **Latest Verified `Bandit` Result:** **2,479 lines scanned, 0 issues identified** (0 Low, 0 Medium, 0 High, 0 `#nosec` suppressions).
