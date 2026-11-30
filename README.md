# Class Rep Feedback Portal (MSc Cybersecurity)

## 1. Project Title and Overview

**Class Rep Feedback Portal (RepDesk)** is a role-based, security-focused web application built for **National College of Ireland — MSc Cybersecurity (Group A & Group B)**. Students can register into their cybersecurity cohort, submit private structured feedback (with optional validated attachments), exchange follow-up replies with their class representative while a ticket is under review, and track resolution status from `New` to `In Review` to `Resolved`. The combined Class Rep Admin console triages submissions across Group A and Group B, posts official responses, advances status, and inspects the security audit trail.

The application applies defense-in-depth controls across database, backend, template rendering, session management, and HTTP transport configuration: Argon2id password hashing, persistent SQLite login throttling, Flask-WTF CSRF protection, strict Jinja2 auto-escaping, parameterised SQLite queries, and server-side RBAC/ownership/status guards.

### Stack
- **Python 3.12**, **Flask 3.1.3**, **SQLite 3** (`PRAGMA foreign_keys = ON`), **Jinja2**, **Flask-WTF (`CSRFProtect`)**, **argon2-cffi (`PasswordHasher`)**, **Werkzeug (`ProxyFix`)**, **pytest**, and **Bandit**.

### Role Matrix

| Capability / Route Scope | Unauthenticated | Student (Own Cohort) | Class Rep Admin (Group A & Group B) |
| :--- | :--- | :--- | :--- |
| Register (`POST /register`) | Allowed (`role='student'` enforced server-side) | Redirected to dashboard | Redirected to dashboard |
| Sign in (`POST /login`) & Sign out (`POST /logout`) | Throttled sign-in + CSRF sign-out | Allowed (`POST /logout` + CSRF) | Allowed (`POST /logout` + CSRF) |
| Create feedback (`New`) & upload attachments | Denied (redirect to login) | Allowed | Denied (`403`) |
| View submission & attachments | Denied (redirect to login) | Own submissions only (`403` on others) | All Group A & Group B submissions |
| Edit / Delete submission | Denied | Own submissions while `New` (`403` once `In Review`/`Resolved`) | Denied (`403`) |
| Student follow-up reply (`POST /feedback/<id>/reply`) | Denied | Own submissions while `In Review` (`409` when `New`/`Resolved`; `403` on others) | Denied (`403`) |
| Class Rep response (`POST /rep/feedback/<id>/respond`) | Denied | Denied (`403`) | Allowed while `New` or `In Review` (`New` → `In Review` by default; `409` when `Resolved`) |
| Change status (`New` → `In Review` → `Resolved`) | Denied | Denied (`403`) | Allowed |
| Security Audit Log (`/rep/audit-log`) | Denied | Denied (`403`) | Allowed |

---

## 2. Key Features & CA2 Additions

### Student Follow-Up Replies on Feedback Under Review
- **`New`:** Students can edit or delete their original submission (`GET/POST /feedback/<id>/edit`, `POST /feedback/<id>/delete`). Follow-up replies are not open yet (`409`). The first Class Rep response moves `New` → `In Review`, locking edits and deletion.
- **`In Review`:** Both the owning student (`POST /feedback/<id>/reply`) and the Class Rep (`POST /rep/feedback/<id>/respond`) can post messages chronologically in the shared conversation thread (`responses` table with explicit `author_role` column from `migrations/004_student_followups.sql`). Student follow-ups preserve status (`In Review`) and keep original submission edits/deletes locked.
- **`Resolved`:** Both authorized users can read the full thread, and new replies from **either role** are rejected (`409`) using atomic SQLite write-time status checks so concurrent resolution cannot leave a reply on a closed thread.
- Reply text is normalized and validated server-side (5–1500 characters; empty/whitespace-only rejected with `400`), HTML-escaped by Jinja2, and omitted from `audit_logs`.

### Persistent Server-Side Login Rate Limiting
- Backed by SQLite (`login_rate_limits` table via `migrations/005_login_rate_limits.sql`) so changing browser sessions or restarting the server does not reset active counters or cooldowns.
- **Two independent scopes:**
  1. **`email_ip` (`<client_ip>|<normalized_email>`):** Default **5** failed attempts within **300 seconds (5 minutes)**. On the 5th failure, a **300-second cooldown** starts; subsequent attempts during cooldown return **HTTP 429** with a `Retry-After` header. Cleared upon successful login.
  2. **`ip` (`<client_ip>`):** Higher independent per-IP threshold (default **20** failures within **300 seconds**, **300-second** cooldown) to mitigate password spraying across many email addresses. Preserved on individual successful logins.
- Rate limits are checked **before** Argon2id verification; unknown emails follow the exact same threshold, generic error responses, `Retry-After` header, and dummy-hash verification timing when allowed.
- Client IP comes strictly from `request.remote_addr`, trusting `X-Forwarded-For` only when `TRUST_PROXY_HOPS > 0` configures Werkzeug `ProxyFix`.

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

## 3. Setup and Installation Instructions

### Prerequisites
- Python **3.12+**

### Local Setup (Windows PowerShell)
1. **Open the repository directory and activate `.venv`:**
   ```powershell
   cd c:\Class_Rep_Feedback
   .\.venv\Scripts\Activate.ps1
   ```
   *(If setting up `.venv` fresh: `python -m venv .venv` then `.\.venv\Scripts\pip.exe install -r requirements.txt`.)*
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

## 4. Fictional Accounts & CA2 Demo Walkthrough

| Name | Email | Password | Role | Cohort |
| :--- | :--- | :--- | :--- | :--- |
| Aoife Brennan | `aoife.brennan@nci-demo.example` | `StudentDemo!2026` | Student | MSc Cybersecurity Group B |
| Ciaran Byrne | `ciaran.byrne@nci-demo.example` | `StudentDemo!2026` | Student | MSc Cybersecurity Group B |
| Niamh Gallagher | `niamh.gallagher@nci-demo.example` | `RepDemo!2026` | Class Rep Admin | MSc Cybersecurity (Group A & Group B) |

### Short CA2 Walkthrough
1. **Student creates ticket & Class Rep moves to `In Review`:** Sign in as Aoife, submit a `New` feedback item (or open an existing `New` one), confirm Edit/Delete work while `New`, then sign in as Niamh and post the first official reply (`New` → `In Review`).
2. **Student follow-up conversation & `Resolved` lock:** Sign back in as Aoife, open the `In Review` ticket, post a follow-up reply (confirming `Student` and `Class Rep` labels appear chronologically and Edit/Delete stay locked). Sign in as Niamh, read the student follow-up, post a final reply with status `Resolved`, and confirm neither student nor rep can post new replies (`409`).
3. **Thread privacy check:** Sign in as Ciaran (`ciaran.byrne@nci-demo.example`) and attempt to navigate directly to Aoife's ticket URL (`/feedback/<id>`) or post a reply — verify **HTTP 403 Access Denied**.
4. **Login rate-limit cooldown:** Sign out, submit 5 wrong passwords for `aoife.brennan@nci-demo.example`, and on the 6th attempt observe **HTTP 429** (`"Too many failed sign-in attempts..."`) with a `Retry-After` response header — even if submitting the valid password or opening a fresh private browser window during the 5-minute cooldown. Inspect `/rep/audit-log` as Niamh to review `LOGIN_RATE_LIMITED`, `STUDENT_FOLLOWUP_POSTED`, and `ACCESS_DENIED` events.

---

## 5. Verification

Run the automated test suite and static security scan:
```powershell
.\.venv\Scripts\python.exe -m pytest -v
.\.venv\Scripts\bandit.exe -r app run.py
```
