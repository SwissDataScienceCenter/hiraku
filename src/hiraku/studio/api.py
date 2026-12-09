"""Local HTTP API for Hiraku Studio."""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import create_engine, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker
from starlette.exceptions import HTTPException as StarletteHTTPException

from ..project import Project
from .agents.manager import AgentManager
from .api_dependencies import current_user, ensure_local_user
from .api_schemas import (
    StudioSettings,
)
from .database import (
    Membership,
    ProjectRow,
    migrate,
)
from .job_manager import JobManager
from .routes.chats import router as chats_router
from .routes.events import router as events_router
from .routes.jobs import router as jobs_router
from .routes.projects import router as projects_router
from .routes.records import router as records_router
from .routes.runtime import router as runtime_router
from .routes.sessions import router as sessions_router
from .routes.settings import router as settings_router


class _StudioFrontend(StaticFiles):
    async def get_response(self, path: str, scope: dict[str, Any]) -> Response:
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code != 404:
                raise
            return await super().get_response("index.html", scope)


def create_app(
    *,
    settings: StudioSettings | None = None,
    engine: Engine | None = None,
) -> FastAPI:
    """Create the Studio API; tests may supply an isolated SQLAlchemy engine."""
    config = settings or StudioSettings.from_env()
    from .storage import studio_preferences, wandb_api_key_from_netrc

    preferences = studio_preferences()
    saved_key = preferences.get("wandb_api_key")
    netrc_key = None
    if os.environ.get("WANDB_API_KEY"):
        wandb_key_source = "environment"
    elif saved_key:
        wandb_key_source = "studio"
    elif netrc_key := wandb_api_key_from_netrc():
        wandb_key_source = "netrc"
    else:
        wandb_key_source = None
    if not os.environ.get("WANDB_API_KEY") and saved_key:
        os.environ["WANDB_API_KEY"] = saved_key
    elif not os.environ.get("WANDB_API_KEY") and netrc_key:
        os.environ["WANDB_API_KEY"] = netrc_key
    if engine is None:
        from .storage import migrate_legacy_database, studio_data_dir

        db_path = studio_data_dir() / "studio.sqlite"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        migrate_legacy_database(db_path)
        db_engine = create_engine(
            f"sqlite:///{db_path}",
            connect_args={"check_same_thread": False, "timeout": 30},
            pool_pre_ping=True,
        )
        from sqlalchemy import event

        @event.listens_for(db_engine, "connect")
        def configure_sqlite(connection, _record) -> None:
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=30000")
            cursor.close()
    else:
        db_engine = engine
        database = db_engine.url.database
        db_path = (
            Path(database).expanduser().resolve()
            if database and database != ":memory:"
            else None
        )
    sessions = sessionmaker(db_engine, expire_on_commit=False)
    app = FastAPI(title="Hiraku Studio API", version="1")
    app.state.engine = db_engine
    app.state.sessions = sessions
    app.state.studio_settings = config
    app.state.wandb_api_key_source = wandb_key_source
    migrate(db_engine)

    app.state.agent_manager = AgentManager(sessions, db_path)
    app.state.job_manager = JobManager(sessions)

    def start_saved_projects() -> None:
        if config.project_path:
            root = Path(config.project_path).expanduser().resolve()
            local = Project.discover(root)
            if local.root != root:
                raise RuntimeError("Studio project path must contain hiraku.yml")
            with sessions() as db:
                user = ensure_local_user(db)
                project = db.scalar(
                    select(ProjectRow).where(ProjectRow.root_path == str(root))
                )
                if project is None:
                    project = ProjectRow(
                        id=str(uuid4()),
                        name=root.name or str(root),
                        root_path=str(root),
                        created_by=user.id,
                    )
                    db.add(project)
                    db.flush()
                if db.get(Membership, (project.id, user.id)) is None:
                    db.add(
                        Membership(project_id=project.id, user_id=user.id, role="owner")
                    )
                db.commit()
        app.state.agent_manager.recover()
        app.state.job_manager.recover()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await asyncio.to_thread(start_saved_projects)
        yield

    app.router.lifespan_context = lifespan

    app.state.current_user_dependency = current_user

    app.include_router(settings_router)
    app.include_router(projects_router)
    app.include_router(records_router)
    app.include_router(jobs_router)
    app.include_router(events_router)
    app.include_router(chats_router)
    app.include_router(sessions_router)
    app.include_router(runtime_router)

    @app.api_route(
        "/api/{path:path}",
        methods=["DELETE", "GET", "OPTIONS", "PATCH", "POST", "PUT"],
        include_in_schema=False,
    )
    def unknown_api_route(path: str) -> None:
        raise HTTPException(status_code=404, detail="Not found")

    static_dir = Path(__file__).with_name("static")
    if static_dir.is_dir():
        app.mount("/", _StudioFrontend(directory=static_dir, html=True), name="studio")
    return app
