"""Domain models representing database entities, relationships, and row mappings."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass


@dataclass(frozen=True)
class UserModel:
    """Application user scoped to a role ('student' or 'rep') and cohort."""

    id: int
    email: str
    full_name: str
    role: str
    cohort: str
    created_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> UserModel:
        """Map a SQLite user row (excluding password_hash) into a domain record."""
        return cls(
            id=int(row["id"]),
            email=str(row["email"]),
            full_name=str(row["full_name"]),
            role=str(row["role"]),
            cohort=str(row["cohort"]),
            created_at=str(row["created_at"]),
        )


@dataclass(frozen=True)
class FeedbackModel:
    """Primary CRUD entity submitted by a student and reviewed by cohort class reps."""

    id: int
    author_id: int
    cohort: str
    title: str
    category: str
    description: str
    status: str
    created_at: str
    updated_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> FeedbackModel:
        """Map a SQLite feedback row into a domain record."""
        return cls(
            id=int(row["id"]),
            author_id=int(row["author_id"]),
            cohort=str(row["cohort"]),
            title=str(row["title"]),
            category=str(row["category"]),
            description=str(row["description"]),
            status=str(row["status"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )


@dataclass(frozen=True)
class ResponseModel:
    """Thread reply (official class rep response or student follow-up) linked to Feedback."""

    id: int
    feedback_id: int
    rep_id: int
    author_role: str
    message: str
    created_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> ResponseModel:
        """Map a SQLite response row into a domain record."""
        role = row["author_role"] if "author_role" in row.keys() else "rep"
        return cls(
            id=int(row["id"]),
            feedback_id=int(row["feedback_id"]),
            rep_id=int(row["rep_id"]),
            author_role=str(role),
            message=str(row["message"]),
            created_at=str(row["created_at"]),
        )


@dataclass(frozen=True)
class AttachmentModel:
    """Secure file or image attachment stored outside static root and linked to Feedback."""

    id: int
    feedback_id: int
    uploader_id: int
    original_filename: str
    stored_filename: str
    content_type: str
    file_size: int
    is_image: bool
    created_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> AttachmentModel:
        """Map a SQLite attachment row into a domain record."""
        return cls(
            id=int(row["id"]),
            feedback_id=int(row["feedback_id"]),
            uploader_id=int(row["uploader_id"]),
            original_filename=str(row["original_filename"]),
            stored_filename=str(row["stored_filename"]),
            content_type=str(row["content_type"]),
            file_size=int(row["file_size"]),
            is_image=bool(row["is_image"]),
            created_at=str(row["created_at"]),
        )


@dataclass(frozen=True)
class AuditLogModel:
    """Append-only security audit entry recording auth, access control, and CRUD events."""

    id: int
    event_type: str
    outcome: str
    actor_id: int | None
    actor_email: str | None
    actor_role: str | None
    cohort: str | None
    target_type: str | None
    target_id: int | None
    ip_address: str
    details: str
    created_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> AuditLogModel:
        """Map a SQLite audit_logs row into a domain record."""
        return cls(
            id=int(row["id"]),
            event_type=str(row["event_type"]),
            outcome=str(row["outcome"]),
            actor_id=int(row["actor_id"]) if row["actor_id"] is not None else None,
            actor_email=str(row["actor_email"]) if row["actor_email"] is not None else None,
            actor_role=str(row["actor_role"]) if row["actor_role"] is not None else None,
            cohort=str(row["cohort"]) if row["cohort"] is not None else None,
            target_type=str(row["target_type"]) if row["target_type"] is not None else None,
            target_id=int(row["target_id"]) if row["target_id"] is not None else None,
            ip_address=str(row["ip_address"]),
            details=str(row["details"]),
            created_at=str(row["created_at"]),
        )
