-- Migration 004: Track reply author role on responses for student follow-up replies
PRAGMA foreign_keys = ON;

ALTER TABLE responses
ADD COLUMN author_role TEXT NOT NULL DEFAULT 'rep'
CHECK (author_role IN ('student', 'rep'));
