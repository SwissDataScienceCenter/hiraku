from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from hiraku.project import Project
from hiraku.studio.schemas import StudioSettings
from hiraku.studio.server import create_app
from hiraku.tracking import Leaderboard


def test_api_reads_local_leaderboards_and_runs(tmp_path) -> None:
    project = Project.create(tmp_path, install_skill=False, install_mcp=False)
    Leaderboard.create(
        project,
        "validation",
        {"type": "csv", "path": "runs.csv"},
    )
    (tmp_path / "runs.csv").write_text(
        "id,record_id,metric.accuracy\nrun-1,baseline,0.9\n",
        encoding="utf-8",
    )
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    settings = StudioSettings()
    with TestClient(create_app(engine=engine, settings=settings)) as client:
        project_id = client.post(
            "/api/v1/projects", json={"path": str(tmp_path)}
        ).json()["id"]
        names = client.get(f"/api/v1/projects/{project_id}/leaderboards").json()
        assert names[0]["name"] == "validation"
        runs = client.get(
            f"/api/v1/projects/{project_id}/leaderboards/validation/runs"
        ).json()
        assert runs[0]["id"] == "run-1"
        assert runs[0]["metrics"] == {"accuracy": 0.9}
