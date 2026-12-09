"""SQLite models and migrations"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    inspect,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Base for Studio's control-plane tables."""


class User(Base):
    __tablename__ = "studio_users"
    __table_args__ = (UniqueConstraint("issuer", "subject"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    issuer: Mapped[str] = mapped_column(String(500))
    subject: Mapped[str] = mapped_column(String(500))
    email: Mapped[str] = mapped_column(String(320))
    name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )


class ProjectRow(Base):
    __tablename__ = "studio_projects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    root_path: Mapped[str] = mapped_column(Text, default="")
    agent_settings_json: Mapped[str] = mapped_column(Text, default="{}")
    created_by: Mapped[str] = mapped_column(ForeignKey("studio_users.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )


class Membership(Base):
    __tablename__ = "studio_memberships"

    project_id: Mapped[str] = mapped_column(
        ForeignKey("studio_projects.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(
        ForeignKey("studio_users.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(String(20))
    joined_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )


class JobRow(Base):
    __tablename__ = "studio_jobs"

    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("studio_projects.id", ondelete="CASCADE")
    )
    submitted_by: Mapped[str] = mapped_column(ForeignKey("studio_users.id"))
    record_id: Mapped[str | None] = mapped_column(String(500))
    state: Mapped[str] = mapped_column(String(20), default="QUEUED")
    executor: Mapped[str] = mapped_column(String(100), default="local-detached")
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class Chat(Base):
    __tablename__ = "studio_chats"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("studio_projects.id", ondelete="CASCADE")
    )
    owner_id: Mapped[str] = mapped_column(ForeignKey("studio_users.id"))
    title: Mapped[str] = mapped_column(String(200))
    objective: Mapped[str] = mapped_column(Text, default="")
    primary_session_id: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class ChatMessage(Base):
    __tablename__ = "studio_chat_messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    chat_id: Mapped[str] = mapped_column(
        ForeignKey("studio_chats.id", ondelete="CASCADE")
    )
    role: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text)
    session_id: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )


class AgentSession(Base):
    __tablename__ = "studio_agent_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("studio_projects.id", ondelete="CASCADE")
    )
    owner_id: Mapped[str] = mapped_column(ForeignKey("studio_users.id"))
    chat_id: Mapped[str | None] = mapped_column(
        ForeignKey("studio_chats.id", ondelete="CASCADE")
    )
    parent_session_id: Mapped[str | None] = mapped_column(String(36))
    task: Mapped[str | None] = mapped_column(Text)
    agent: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(30), default="queued")
    native_session_id: Mapped[str | None] = mapped_column(String(500))
    worktree_path: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class SessionEvent(Base):
    __tablename__ = "studio_session_events"
    __table_args__ = (UniqueConstraint("session_id", "delivery_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(
        ForeignKey("studio_agent_sessions.id", ondelete="CASCADE")
    )
    source: Mapped[str] = mapped_column(String(20))
    kind: Mapped[str] = mapped_column(String(100))
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    delivery_id: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )


class Event(Base):
    __tablename__ = "studio_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("studio_projects.id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(String(100))
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )


def migrate(engine) -> None:
    """Migrate legacy runner-owned rows to local session and job ownership."""
    _remove_runner_ownership(engine)
    Base.metadata.create_all(engine)
    project_columns = {
        column["name"] for column in inspect(engine).get_columns("studio_projects")
    }
    if "agent_settings_json" not in project_columns:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "ALTER TABLE studio_projects "
                    "ADD COLUMN agent_settings_json TEXT DEFAULT '{}'"
                )
            )
    columns = {
        column["name"]
        for column in inspect(engine).get_columns("studio_session_events")
    }
    if "delivery_id" not in columns:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "ALTER TABLE studio_session_events "
                    "ADD COLUMN delivery_id VARCHAR(100)"
                )
            )
            connection.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS ix_session_event_delivery "
                    "ON studio_session_events (session_id, delivery_id)"
                )
            )


def _remove_runner_ownership(engine) -> None:
    tables = set(inspect(engine).get_table_names())
    if "studio_runners" not in tables:
        return
    with engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        connection.commit()
        with connection.begin():
            if "studio_jobs" in tables and "runner_id" in {
                item["name"] for item in inspect(connection).get_columns("studio_jobs")
            }:
                connection.exec_driver_sql(
                    "CREATE TABLE studio_jobs_new ("
                    "id VARCHAR(100) PRIMARY KEY, "
                    "project_id VARCHAR(36) NOT NULL REFERENCES "
                    "studio_projects(id) ON DELETE CASCADE, "
                    "submitted_by VARCHAR(36) NOT NULL REFERENCES studio_users(id), "
                    "record_id VARCHAR(500), state VARCHAR(20) "
                    "NOT NULL DEFAULT 'QUEUED', "
                    "executor VARCHAR(100) NOT NULL DEFAULT 'local-detached', "
                    "payload_json TEXT NOT NULL DEFAULT '{}', "
                    "updated_at DATETIME NOT NULL)"
                )
                connection.exec_driver_sql(
                    "INSERT INTO studio_jobs_new "
                    "(id, project_id, submitted_by, record_id, state, executor, "
                    "payload_json, updated_at) "
                    "SELECT id, project_id, submitted_by, record_id, state, "
                    "executor, payload_json, updated_at "
                    "FROM studio_jobs"
                )
                connection.exec_driver_sql("DROP TABLE studio_jobs")
                connection.exec_driver_sql(
                    "ALTER TABLE studio_jobs_new RENAME TO studio_jobs"
                )
            if "studio_agent_sessions" in tables and "runner_id" in {
                item["name"]
                for item in inspect(connection).get_columns("studio_agent_sessions")
            }:
                connection.exec_driver_sql(
                    "CREATE TABLE studio_agent_sessions_new ("
                    "id VARCHAR(36) PRIMARY KEY, "
                    "project_id VARCHAR(36) NOT NULL REFERENCES "
                    "studio_projects(id) ON DELETE CASCADE, "
                    "owner_id VARCHAR(36) NOT NULL REFERENCES studio_users(id), "
                    "chat_id VARCHAR(36) REFERENCES studio_chats(id) "
                    "ON DELETE CASCADE, "
                    "parent_session_id VARCHAR(36), task TEXT, "
                    "agent VARCHAR(100) NOT NULL, "
                    "status VARCHAR(30) NOT NULL DEFAULT 'queued', "
                    "native_session_id VARCHAR(500), worktree_path TEXT, "
                    "created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL)"
                )
                connection.exec_driver_sql(
                    "INSERT INTO studio_agent_sessions_new "
                    "(id, project_id, owner_id, chat_id, parent_session_id, task, "
                    "agent, status, "
                    "native_session_id, worktree_path, created_at, updated_at) "
                    "SELECT id, project_id, owner_id, chat_id, parent_session_id, "
                    "task, agent, status, "
                    "native_session_id, worktree_path, created_at, updated_at "
                    "FROM studio_agent_sessions"
                )
                connection.exec_driver_sql("DROP TABLE studio_agent_sessions")
                connection.exec_driver_sql(
                    "ALTER TABLE studio_agent_sessions_new RENAME TO "
                    "studio_agent_sessions"
                )
            connection.exec_driver_sql("DROP TABLE studio_runners")
        connection.exec_driver_sql("PRAGMA foreign_keys=ON")
