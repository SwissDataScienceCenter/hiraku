import sqlite3

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from hiraku.persistence.database import AgentSession, Base, Message, ProjectRow


def test_local_database_persists_open_project_path(tmp_path) -> None:
    database = tmp_path / "studio.sqlite"
    engine = create_engine(f"sqlite:///{database}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(
            ProjectRow(
                id="project",
                name="Study",
                root_path=str(tmp_path),
            )
        )
        db.add(
            AgentSession(
                id="session",
                project_id="project",
                agent="opencode",
                title="Study session",
            )
        )
        db.add(
            Message(
                id="message",
                session_id="session",
                role="user",
                content="Start the study",
                delivery_id="delivery-1",
            )
        )
        db.commit()

    with Session(engine) as db:
        project = db.scalar(select(ProjectRow))
        assert project is not None and project.root_path == str(tmp_path)
        assert project.agent_settings == {}


def test_incompatible_studio_database_fails_without_resetting_data(tmp_path) -> None:
    from hiraku.studio.server import create_app

    database = tmp_path / "old-studio.sqlite"
    with sqlite3.connect(database) as connection:
        connection.execute(
            "CREATE TABLE studio_agent_sessions (id TEXT PRIMARY KEY, project_id TEXT)"
        )
        connection.execute(
            "INSERT INTO studio_agent_sessions VALUES ('old', 'project')"
        )

    with pytest.raises(
        RuntimeError, match="incompatible schema.*left unchanged"
    ) as err:
        create_app(engine=create_engine(f"sqlite:///{database}"))

    assert "inbox_cursor" in str(err.value)
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT id FROM studio_agent_sessions"
        ).fetchone() == ("old",)
        assert (
            connection.execute(
                "SELECT name FROM sqlite_master WHERE name='studio_session_commands'"
            ).fetchone()
            is None
        )
