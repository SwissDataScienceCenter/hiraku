from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from hiraku.studio.api import StudioSettings, create_app


def test_leaderboard_sync_preserves_failed_sources_and_exposes_empty_ones() -> None:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    app = create_app(
        settings=StudioSettings(session_secret="test-secret", cookie_secure=False),
        engine=engine,
        create_schema=True,
    )
    with TestClient(app) as client:
        client.post(
            "/api/v1/auth/register",
            json={"email": "runner@example.org", "password": "long test password"},
        )
        project_id = client.post("/api/v1/projects", json={"name": "Tracking"}).json()[
            "id"
        ]
        runner = client.post(
            f"/api/v1/projects/{project_id}/runners",
            json={"name": "local", "capabilities": []},
        ).json()
        headers = {"Authorization": f"Bearer {runner['token']}"}
        sync_url = "/api/v1/runner/leaderboards/sync-all"
        runs_url = f"/api/v1/projects/{project_id}/leaderboards/validation/runs"

        synced = client.post(
            sync_url,
            headers=headers,
            json={
                "names": ["empty", "validation"],
                "items": [
                    {"name": "empty", "source_type": "wandb", "runs": []},
                    {
                        "name": "validation",
                        "source_type": "mlflow",
                        "metrics": [{"name": "accuracy", "direction": "maximize"}],
                        "runs": [{"id": "run-1", "metrics": {"accuracy": 0.9}}],
                    },
                ],
            },
        )
        assert synced.status_code == 200
        assert [
            item["name"]
            for item in client.get(f"/api/v1/projects/{project_id}/leaderboards").json()
        ] == ["empty", "validation"]
        assert (
            client.get(f"/api/v1/projects/{project_id}/leaderboards/empty/runs").json()
            == []
        )

        failed_refresh = client.post(
            sync_url,
            headers=headers,
            json={
                "names": ["empty", "validation"],
                "items": [
                    {"name": "validation", "source_type": "mlflow", "runs": None}
                ],
            },
        )
        assert failed_refresh.status_code == 200
        assert [run["id"] for run in client.get(runs_url).json()] == ["run-1"]

        removed = client.post(
            sync_url, headers=headers, json={"names": ["empty"], "items": []}
        )
        assert removed.status_code == 200
        assert [
            item["name"]
            for item in client.get(f"/api/v1/projects/{project_id}/leaderboards").json()
        ] == ["empty"]
