-- Migration 005: Persistent server-side login rate-limit buckets and cooldowns
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS login_rate_limits (
    scope TEXT NOT NULL CHECK (scope IN ('email_ip', 'ip')),
    bucket_key TEXT NOT NULL,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    window_started_at REAL NOT NULL,
    locked_until REAL NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL,
    PRIMARY KEY (scope, bucket_key)
);

CREATE INDEX IF NOT EXISTS idx_login_rate_limits_updated_at
ON login_rate_limits(updated_at);
