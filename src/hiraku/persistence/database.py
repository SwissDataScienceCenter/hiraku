"""SQLite models and engine setup shared by Hiraku runtime capabilities."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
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
    create_engine,
    event,
    inspect,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Base for Studio persistence models."""


def open_database(database: Path | None = None) -> Engine:
    """Initialize the local Hiraku runtime database."""
    if database is None:
        from .storage import studio_data_dir

        database = studio_data_dir() / "studio.sqlite"

    database = database.expanduser().resolve()
    database.parent.mkdir(parents=True, exist_ok=True)

    engine = create_engine(
        f"sqlite:///{database}",
        connect_args={
            "check_same_thread": False,
            "timeout": 30,
        },
        pool_pre_ping=True,
    )

    @event.listens_for(engine, "connect")
    def configure_sqlite(connection, _record) -> None:
        cursor = connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=30000")
        finally:
            cursor.close()

    try:
        validate_database_schema(engine)
        Base.metadata.create_all(engine)
    except Exception:
        engine.dispose()
        raise

    return engine


def validate_database_schema(engine) -> None:
    """Reject an existing Studio schema that cannot hold the current models."""
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    studio_tables = set(Base.metadata.tables)
    if not existing_tables.intersection(studio_tables):
        return

    issues = []
    for table_name, table in Base.metadata.tables.items():
        if table_name not in existing_tables:
            # These monitoring tables were added after Studio's first schema.
            # SQLAlchemy creates them below without altering existing data.
            if table_name in {
                "studio_workflow_executions",
                "studio_workflow_tasks",
            }:
                continue
            issues.append(f"missing table {table_name}")
            continue
        existing_columns = {
            column["name"] for column in inspector.get_columns(table_name)
        }
        missing_columns = sorted(
            column.name
            for column in table.columns
            if column.name not in existing_columns
        )
        if missing_columns:
            issues.append(
                f"{table_name} is missing columns: {', '.join(missing_columns)}"
            )
    if issues:
        details = "; ".join(issues)
        raise RuntimeError(
            "The Hiraku runtime database has an incompatible schema and was left "
            "unchanged: "
            f"{details}. Stop Studio, back up the database file, then move it aside "
            "and restart Studio to create a fresh database."
        )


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
    __table_args__ = (
        Index("ix_sessions_project_status", "project_id", "status"),
        UniqueConstraint("project_id", "idempotency_key"),
    )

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
    idempotency_key: Mapped[str | None] = mapped_column(String(200))

    native_session_id: Mapped[str | None] = mapped_column(String(500))
    worktree_path: Mapped[str | None] = mapped_column(Text)
    inbox_cursor: Mapped[int] = mapped_column(Integer, default=0)
    inflight_command_id: Mapped[str | None] = mapped_column(String(36))
    pending_interactions: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    recovery_attempts: Mapped[int] = mapped_column(Integer, default=0)
    keeper_pid: Mapped[int | None] = mapped_column(Integer)
    keeper_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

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


class SessionCommand(Base):
    """Durable operations claimed and acknowledged by a session keeper."""

    __tablename__ = "studio_session_commands"
    __table_args__ = (
        UniqueConstraint("session_id", "delivery_id"),
        Index("ix_session_commands_pending", "session_id", "status", "id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(
        ForeignKey("studio_agent_sessions.id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(String(100))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    delivery_id: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(20), default="pending")
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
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


class WorkflowExecution(Base):
    """Durable metadata for one native graph execution."""

    __tablename__ = "studio_workflow_executions"
    __table_args__ = (
        Index("ix_workflows_project_updated", "project_id", "updated_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("studio_projects.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    objective: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(30), default="running")
    graph: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    definition_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    inputs: Mapped[Any] = mapped_column(JSON, default=dict)
    outputs: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text)
    process_id: Mapped[int] = mapped_column(Integer)
    host_id: Mapped[str] = mapped_column(String(100))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class WorkflowTask(Base):
    """One native LangGraph task execution, including repeated node calls."""

    __tablename__ = "studio_workflow_tasks"
    __table_args__ = (
        UniqueConstraint("workflow_id", "task_id", "namespace"),
        Index("ix_workflow_tasks_order", "workflow_id", "started_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workflow_id: Mapped[str] = mapped_column(
        ForeignKey("studio_workflow_executions.id", ondelete="CASCADE"), index=True
    )
    task_id: Mapped[str] = mapped_column(String(100))
    namespace: Mapped[list[str]] = mapped_column(JSON, default=list)
    node_name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(30), default="pending")
    input: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    output: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text)
    session_id: Mapped[str | None] = mapped_column(
        ForeignKey("studio_agent_sessions.id", ondelete="SET NULL"), index=True
    )
    turn_id: Mapped[str | None] = mapped_column(String(200))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
