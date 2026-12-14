"""Local HTTP API for Hiraku Studio."""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from ipaddress import ip_address
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Response
from fastapi import Request as ApiRequest
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker
from starlette.exceptions import HTTPException as StarletteHTTPException

from ..agents import AgentSessions
from ..agents.manager import AgentManager
from ..agents.registry import AgentRegistry
from ..errors import EventConflictError
from ..persistence.database import (
    Base,
    ProjectRow,
    open_database,
    validate_database_schema,
)
from ..persistence.storage import studio_preferences, wandb_api_key_from_netrc
from ..project import Project
from .routes.events import router as events_router
from .routes.jobs import router as jobs_router
from .routes.projects import router as projects_router
from .routes.records import router as records_router
from .routes.runtime import router as runtime_router
from .routes.sessions import router as sessions_router
from .routes.settings import router as settings_router
from .routes.workflows import router as workflows_router
from .schemas import StudioSettings

logger = logging.getLogger(__name__)


class _StudioFrontend(StaticFiles):
    async def get_response(self, path: str, scope: dict[str, Any]) -> Response:
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code != 404:
                raise
            return await super().get_response("index.html", scope)


def _is_loopback_host(host: str, *, allow_testserver: bool = False) -> bool:
    if host == "localhost" or (allow_testserver and host == "testserver"):
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


def create_app(
    *,
    settings: StudioSettings | None = None,
    engine: Engine | None = None,
) -> FastAPI:
    """Create the Studio API; tests may supply an isolated SQLAlchemy engine."""
    allow_testserver = engine is not None
    config = settings or StudioSettings.from_env()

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
        db_engine = open_database()
    else:
        db_engine = engine
        validate_database_schema(db_engine)
        Base.metadata.create_all(db_engine)

    database = db_engine.url.database

    db_path = (
        Path(database).expanduser().resolve()
        if database and database != ":memory:"
        else None
    )

    sessions = sessionmaker(
        db_engine,
        expire_on_commit=False,
    )
    app = FastAPI(title="Hiraku Studio API", version="1")

    @app.exception_handler(EventConflictError)
    async def event_conflict_handler(_request: ApiRequest, exc: EventConflictError):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.middleware("http")
    async def protect_localhost(request: ApiRequest, call_next):
        host = request.url.hostname or ""
        if not _is_loopback_host(host, allow_testserver=allow_testserver):
            return Response("Invalid Host header", status_code=400)
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            fetch_site = request.headers.get("sec-fetch-site")
            if fetch_site == "cross-site":
                return Response("Cross-site request rejected", status_code=403)
            origin = request.headers.get("origin")
            if origin:
                origin_parts = urlsplit(origin)
                origin_host = origin_parts.hostname or ""
                if (
                    not _is_loopback_host(
                        origin_host, allow_testserver=allow_testserver
                    )
                    or origin_parts.netloc.lower()
                    != request.headers.get("host", "").lower()
                    or origin_parts.scheme != request.url.scheme
                ):
                    return Response("Cross-origin request rejected", status_code=403)
        return await call_next(request)

    app.state.engine = db_engine
    app.state.sessions = sessions
    app.state.studio_settings = config
    app.state.wandb_api_key_source = wandb_key_source

    app.state.agent_registry = AgentRegistry()
    app.state.agent_manager = AgentManager(
        sessions, db_path, registry=app.state.agent_registry
    )
    app.state.agent_sessions = AgentSessions(app.state.agent_manager)
    app.state.workflow_tasks = set()

    def start_saved_projects() -> None:
        app.state.agent_registry.refresh()
        if config.project_path:
            root = Path(config.project_path).expanduser().resolve()
            local = Project.discover(root)
            if local.root != root:
                raise RuntimeError("Studio project path must contain hiraku.yml")
            with sessions() as db:
                project = db.scalar(
                    select(ProjectRow).where(ProjectRow.root_path == str(root))
                )
                if project is None:
                    project = ProjectRow(
                        id=str(uuid4()),
                        name=root.name or str(root),
                        root_path=str(root),
                    )
                    db.add(project)
                db.commit()
        app.state.agent_manager.recover()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        start_saved_projects()

        async def recover_sessions() -> None:
            while True:
                try:
                    await asyncio.to_thread(app.state.agent_manager.recover)
                except Exception:
                    logger.exception("Could not reconcile ACP sessions")
                await asyncio.sleep(2)

        recovery_task = asyncio.create_task(recover_sessions())
        try:
            yield
        finally:
            recovery_task.cancel()
            workflow_tasks = list(app.state.workflow_tasks)
            for task in workflow_tasks:
                task.cancel()
            await asyncio.gather(recovery_task, *workflow_tasks, return_exceptions=True)

    app.router.lifespan_context = lifespan

    app.include_router(settings_router)
    app.include_router(workflows_router)
    app.include_router(projects_router)
    app.include_router(records_router)
    app.include_router(jobs_router)
    app.include_router(events_router)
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
