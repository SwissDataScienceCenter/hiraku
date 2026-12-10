from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from hiraku.studio.database import AgentSession, Base, Message, ProjectRow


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
