"""Shared setup for the standalone AgentSessions examples."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from hiraku.studio.agents.manager import AgentManager
from hiraku.studio.agents.runtime import AgentSessions
from hiraku.studio.database import ProjectRow, validate_database_schema
from hiraku.studio.storage import studio_data_dir


def open_project_sessions(project_path: str | Path):
    """Connect to Studio's database and resolve a previously registered project."""
    database = studio_data_dir() / "studio.sqlite"
    if not database.is_file():
        raise FileNotFoundError(
            f"Studio database was not found at {database}; start Studio first"
        )
    engine = create_engine(
        f"sqlite:///{database}",
        connect_args={"check_same_thread": False, "timeout": 30},
        pool_pre_ping=True,
    )

    @event.listens_for(engine, "connect")
    def configure_sqlite(connection, _record) -> None:
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.close()

    validate_database_schema(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    root = Path(project_path).expanduser().resolve()
    with sessions() as db:
        project_id = db.scalar(
            select(ProjectRow.id).where(ProjectRow.root_path == str(root))
        )
    if project_id is None:
        engine.dispose()
        raise ValueError(
            f"Project {root} is not registered in Studio; add it in Studio first"
        )
    return engine, AgentSessions(AgentManager(sessions, database)), project_id
