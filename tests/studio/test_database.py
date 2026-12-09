from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from hiraku.studio.database import Base, ProjectRow, User


def test_local_database_persists_open_project_path(tmp_path) -> None:
    database = tmp_path / "studio.sqlite"
    engine = create_engine(f"sqlite:///{database}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(
            User(
                id="local-user",
                issuer="local",
                subject="local",
                email="local@hiraku",
                name="Local researcher",
            )
        )
        db.add(
            ProjectRow(
                id="project",
                name="Study",
                root_path=str(tmp_path),
                created_by="local-user",
            )
        )
        db.commit()

    with Session(engine) as db:
        project = db.scalar(select(ProjectRow))
        assert project is not None and project.root_path == str(tmp_path)
