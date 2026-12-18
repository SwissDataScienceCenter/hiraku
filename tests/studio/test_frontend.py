from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from hiraku.studio.schemas import StudioSettings
from hiraku.studio.server import _StudioFrontend, create_app


def test_static_frontend_falls_back_to_spa_entrypoint(tmp_path) -> None:
    (tmp_path / "index.html").write_text("<main>Hiraku Studio</main>")
    app = FastAPI()
    app.mount("/", _StudioFrontend(directory=tmp_path, html=True), name="studio")

    with TestClient(app) as client:
        response = client.get("/projects/local/records")

    assert response.status_code == 200
    assert response.text == "<main>Hiraku Studio</main>"


def test_router_modules_keep_public_paths_and_are_app_scoped(tmp_path) -> None:
    settings = StudioSettings()
    first = create_app(
        settings=settings,
        engine=create_engine(f"sqlite:///{tmp_path / 'first.sqlite'}"),
    )
    second = create_app(
        settings=settings,
        engine=create_engine(f"sqlite:///{tmp_path / 'second.sqlite'}"),
    )

    for app in (first, second):
        schema = app.openapi()
        assert "/api/v1/projects" in schema["paths"]
        assert "/api/v1/projects/{project_id}/records/{record_id}" in schema["paths"]
        assert "/api/v1/projects/{project_id}/jobs" in schema["paths"]
        assert "/api/v1/projects/{project_id}/events/agui" in schema["paths"]
        assert "/api/v1/projects/{project_id}/events/stream" not in schema["paths"]
        assert "/api/v1/projects/{project_id}/workflows" in schema["paths"]
        assert (
            "/api/v1/projects/{project_id}/workflows/{workflow_id}" in schema["paths"]
        )
        assert "/api/v1/projects/{project_id}/sessions" in schema["paths"]
        assert "/api/v1/projects/{project_id}/chats" not in schema["paths"]
        assert len(schema["paths"]["/api/v1/projects"]["get"]["tags"]) == 1
