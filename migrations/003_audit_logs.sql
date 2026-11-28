-- Migration 003: Append-only security audit log for authentication, authorization, and CRUD events
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('SUCCESS', 'DENIED')),
    actor_id INTEGER,
    actor_email TEXT,
    actor_role TEXT,
    cohort TEXT,
    target_type TEXT,
    target_id INTEGER,
    ip_address TEXT NOT NULL,
    details TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (actor_id) REFERENCES users(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_audit_logs_cohort_created ON audit_logs(cohort, id DESC);
CREATE INDEX IF NOT EXISTS idx_audit_logs_event_type ON audit_logs(event_type);
