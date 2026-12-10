"""SQLite persistence models for Hiraku Studio."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Base for Studio persistence models."""


class ProjectRow(Base):
    __tablename__ = "studio_projects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    root_path: Mapped[str] = mapped_column(Text, unique=True)
    agent_settings: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class AgentSession(Base):
    __tablename__ = "studio_agent_sessions"
    __table_args__ = (Index("ix_sessions_project_status", "project_id", "status"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(
        ForeignKey(
            "studio_projects.id",
            ondelete="CASCADE",
        )
    )
    parent_session_id: Mapped[str | None] = mapped_column(
        ForeignKey(
            "studio_agent_sessions.id",
            ondelete="SET NULL",
        ),
        index=True,
    )

    title: Mapped[str] = mapped_column(String(200), default="New session")
    objective: Mapped[str] = mapped_column(Text, default="")

    agent: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(30), default="queued")

    native_session_id: Mapped[str | None] = mapped_column(String(500))
    worktree_path: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        onupdate=utcnow,
    )


class Message(Base):
    __tablename__ = "studio_messages"
    __table_args__ = (
        UniqueConstraint("session_id", "delivery_id"),
        Index("ix_messages_session_created", "session_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    session_id: Mapped[str] = mapped_column(
        ForeignKey(
            "studio_agent_sessions.id",
            ondelete="CASCADE",
        )
    )

    role: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text)
    delivery_id: Mapped[str | None] = mapped_column(String(100))

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class SessionEvent(Base):
    __tablename__ = "studio_session_events"
    __table_args__ = (
        UniqueConstraint("session_id", "delivery_id"),
        Index("ix_session_events_cursor", "session_id", "id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(
        ForeignKey(
            "studio_agent_sessions.id",
            ondelete="CASCADE",
        )
    )

    source: Mapped[str] = mapped_column(String(20))
    kind: Mapped[str] = mapped_column(String(100))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    delivery_id: Mapped[str | None] = mapped_column(String(100))

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class JobRow(Base):
    __tablename__ = "studio_jobs"

    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    project_id: Mapped[str] = mapped_column(
        ForeignKey(
            "studio_projects.id",
            ondelete="CASCADE",
        ),
        index=True,
    )
    session_id: Mapped[str | None] = mapped_column(
        ForeignKey(
            "studio_agent_sessions.id",
            ondelete="SET NULL",
        ),
        index=True,
    )
    record_id: Mapped[str | None] = mapped_column(String(500), index=True)

    state: Mapped[str] = mapped_column(String(20), default="QUEUED")
    executor: Mapped[str] = mapped_column(String(100), default="local-detached")
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        onupdate=utcnow,
    )


class ProjectEvent(Base):
    __tablename__ = "studio_project_events"
    __table_args__ = (
        Index("ix_project_events_cursor", "project_id", "id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[str] = mapped_column(
        ForeignKey(
            "studio_projects.id",
            ondelete="CASCADE",
        )
    )

    kind: Mapped[str] = mapped_column(String(100))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
