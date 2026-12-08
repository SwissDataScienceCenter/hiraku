"""HTTP control plane for collaborative Hiraku projects."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import create_engine, delete, or_, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from starlette.middleware.sessions import SessionMiddleware

from ..record import Record
from .database import (
    AgentSession,
    Base,
    Chat,
    ChatMessage,
    Event,
    Invitation,
    JobRow,
    LeaderboardConfig,
    LeaderboardRun,
    Membership,
    ProjectRow,
    RecordRow,
    Runner,
    SessionEvent,
    User,
)

_EDITOR_ROLES = {"owner", "editor"}


class StudioSettings(BaseModel):
    """Runtime configuration read from the environment by ``create_app``."""

    model_config = ConfigDict(extra="forbid")
    database_url: str = "postgresql+psycopg://localhost/hiraku_studio"
    public_url: str = "http://localhost:5173"
    session_secret: str = ""
    cookie_secure: bool = True

    @classmethod
    def from_env(cls) -> StudioSettings:
        return cls(
            database_url=os.environ.get(
                "HIRAKU_STUDIO_DATABASE_URL", cls.model_fields["database_url"].default
            ),
            public_url=os.environ.get(
                "HIRAKU_STUDIO_PUBLIC_URL", cls.model_fields["public_url"].default
            ),
            session_secret=os.environ.get("HIRAKU_STUDIO_SESSION_SECRET", ""),
            cookie_secure=os.environ.get("HIRAKU_STUDIO_COOKIE_SECURE", "true").lower()
            == "true",
        )


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=8, max_length=128)


class InvitationCreate(BaseModel):
    role: str = "editor"


class RunnerCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    capabilities: list[str] = Field(default_factory=list)


class JobCreate(BaseModel):
    runner_id: str
    command: list[str] = Field(min_length=1)
    executor: str = "local-detached"
    record_id: str | None = None
    directory: str | None = None


class JobUpdate(BaseModel):
    state: str
    result: dict[str, Any] = Field(default_factory=dict)


class SessionCreate(BaseModel):
    runner_id: str
    agent: str


class ChatCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    objective: str = Field(min_length=1, max_length=100_000)
    runner_id: str
    agent: str

    @field_validator("title", "objective")
    @classmethod
    def require_nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Value cannot be blank")
        return value.strip()


class ChatPrompt(BaseModel):
    text: str = Field(min_length=1, max_length=100_000)
    client_id: str | None = Field(default=None, max_length=100)
    session_id: str | None = None

    @field_validator("text")
    @classmethod
    def require_nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Message cannot be blank")
        return value.strip()


class ChatMessageCreate(BaseModel):
    content: str = Field(min_length=1, max_length=100_000)


class ChildSessionCreate(BaseModel):
    agent: str
    task: str = Field(min_length=1, max_length=100_000)

    @field_validator("task")
    @classmethod
    def require_nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Task cannot be blank")
        return value.strip()


class LeaderboardSync(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    runs: list[dict[str, Any]]


class LeaderboardMetricSync(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    direction: Literal["minimize", "maximize"] | None = None


class LeaderboardSnapshot(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    source_type: Literal["csv", "mlflow", "wandb"]
    metrics: list[LeaderboardMetricSync] | None = None
    runs: list[dict[str, Any]] | None = None


class LeaderboardsSync(BaseModel):
    names: list[str]
    items: list[LeaderboardSnapshot]

    @field_validator("names")
    @classmethod
    def validate_names(cls, names: list[str]) -> list[str]:
        if len(names) != len(set(names)) or any(
            not name.strip() or len(name) > 200 for name in names
        ):
            raise ValueError("Leaderboard names must be unique and nonempty")
        return names


class SessionUpdate(BaseModel):
    status: Literal[
        "starting", "active", "cancel_requested", "completed", "failed", "cancelled"
    ]
    native_session_id: str | None = None
    worktree_path: str | None = None


class SessionEventCreate(BaseModel):
    kind: str = Field(min_length=1, max_length=100)
    payload: dict[str, Any] = Field(default_factory=dict)


class SessionPrompt(BaseModel):
    text: str = Field(min_length=1, max_length=100_000)
    client_id: str | None = None


class PermissionDecision(BaseModel):
    decision: str


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _password_hash(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 310_000)
    return f"pbkdf2_sha256${salt.hex()}${digest.hex()}"


def _verify_password(password: str, encoded: str | None) -> bool:
    if not encoded:
        return False
    algorithm, salt, digest = encoded.split("$", 2)
    actual = _password_hash(password, bytes.fromhex(salt)).rsplit("$", 1)[1]
    return algorithm == "pbkdf2_sha256" and hmac.compare_digest(actual, digest)


def _event(db: Session, project_id: str, kind: str, payload: dict[str, Any]) -> None:
    db.add(Event(project_id=project_id, kind=kind, payload_json=json.dumps(payload)))


def _lock_session_events(db: Session, session_id: str) -> None:
    # Serialize per-session inserts so an ID cursor cannot skip a late commit.
    db.execute(
        update(AgentSession)
        .where(AgentSession.id == session_id)
        .values(updated_at=datetime.now(UTC))
    )


def _session_event(
    db: Session, session_id: str, source: str, kind: str, payload: dict[str, Any]
) -> SessionEvent:
    _lock_session_events(db, session_id)
    event = SessionEvent(
        session_id=session_id,
        source=source,
        kind=kind,
        payload_json=json.dumps(payload),
    )
    db.add(event)
    return event


def create_app(
    *,
    settings: StudioSettings | None = None,
    engine: Engine | None = None,
    create_schema: bool = False,
) -> FastAPI:
    """Create the Studio API; tests may supply an isolated SQLAlchemy engine."""
    config = settings or StudioSettings.from_env()
    db_engine = engine or create_engine(config.database_url, pool_pre_ping=True)
    sessions = sessionmaker(db_engine, expire_on_commit=False)
    app = FastAPI(title="Hiraku Studio API", version="1")
    app.state.engine = db_engine
    app.state.sessions = sessions
    app.add_middleware(
        SessionMiddleware,
        secret_key=config.session_secret or secrets.token_urlsafe(32),
        same_site="lax",
        https_only=config.cookie_secure,
    )

    if create_schema:
        Base.metadata.create_all(db_engine)

    def get_db() -> Generator[Session, None, None]:
        with sessions() as db:
            yield db

    def current_user(request: Request, db: Session = Depends(get_db)) -> User:
        identity = request.session.get("identity")
        if not identity:
            raise HTTPException(status_code=401, detail="Sign-in required")
        user = db.get(User, identity["user_id"])
        if user is None:
            request.session.clear()
            raise HTTPException(status_code=401, detail="Sign-in required")
        return user

    def require_member(
        project_id: str,
        db: Session,
        user: User,
        roles: set[str] | None = None,
    ) -> Membership:
        membership = db.get(Membership, (project_id, user.id))
        if membership is None or (roles is not None and membership.role not in roles):
            raise HTTPException(status_code=403, detail="Project access denied")
        return membership

    def current_runner(
        authorization: str | None = Header(default=None),
        db: Session = Depends(get_db),
    ) -> Runner:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="Runner token required")
        runner = db.scalar(
            select(Runner).where(
                Runner.token_hash == _hash_token(authorization.removeprefix("Bearer ")),
                Runner.is_active.is_(True),
            )
        )
        if runner is None:
            raise HTTPException(status_code=401, detail="Invalid runner token")
        return runner

    app.state.current_user_dependency = current_user
    app.state.current_runner_dependency = current_runner

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/v1/auth/register", status_code=201)
    def register(
        body: Credentials, request: Request, db: Session = Depends(get_db)
    ) -> dict[str, str]:
        email = body.email.strip().lower()
        if "@" not in email:
            raise HTTPException(status_code=422, detail="Enter a valid email address")
        if db.scalar(select(User).where(User.email == email)):
            raise HTTPException(status_code=409, detail="Email is already registered")
        user = User(
            id=str(uuid4()),
            issuer="local",
            subject=email,
            email=email,
            name=email,
            password_hash=_password_hash(body.password),
        )
        db.add(user)
        db.commit()
        request.session["identity"] = {"user_id": user.id}
        return {"id": user.id, "email": email, "name": email}

    @app.post("/api/v1/auth/login")
    def login(
        body: Credentials, request: Request, db: Session = Depends(get_db)
    ) -> dict[str, str]:
        email = body.email.strip().lower()
        user = db.scalar(select(User).where(User.email == email))
        if user is None or not _verify_password(body.password, user.password_hash):
            raise HTTPException(
                status_code=401, detail="Email or password is incorrect"
            )
        request.session["identity"] = {"user_id": user.id}
        return {"id": user.id, "email": email, "name": user.name}

    @app.post("/api/v1/auth/logout", status_code=204)
    def logout(request: Request) -> Response:
        request.session.clear()
        return Response(status_code=204)

    @app.get("/api/v1/me")
    def me(user: User = Depends(current_user)) -> dict[str, str]:
        return {"id": user.id, "email": user.email, "name": user.name}

    @app.get("/api/v1/projects")
    def list_projects(
        user: User = Depends(current_user), db: Session = Depends(get_db)
    ) -> list[dict[str, Any]]:
        rows = db.execute(
            select(ProjectRow, Membership.role)
            .join(Membership, Membership.project_id == ProjectRow.id)
            .where(Membership.user_id == user.id)
            .order_by(ProjectRow.created_at.desc())
        )
        return [
            {
                "id": project.id,
                "name": project.name,
                "role": role,
                "created_at": project.created_at.isoformat(),
            }
            for project, role in rows
        ]

    @app.post("/api/v1/projects", status_code=201)
    def create_project(
        body: ProjectCreate,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict[str, str]:
        project = ProjectRow(
            id=str(uuid4()), name=body.name.strip(), created_by=user.id
        )
        if not project.name:
            raise HTTPException(status_code=422, detail="Project name cannot be blank")
        db.add(project)
        db.flush()
        db.add(Membership(project_id=project.id, user_id=user.id, role="owner"))
        db.commit()
        return {"id": project.id, "name": project.name, "role": "owner"}

    @app.get("/api/v1/projects/{project_id}/records")
    def list_records(
        project_id: str,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        require_member(project_id, db, user)
        records = db.scalars(
            select(RecordRow)
            .where(RecordRow.project_id == project_id)
            .order_by(RecordRow.id)
        )
        return [_record_response(row) for row in records]

    @app.get("/api/v1/projects/{project_id}/records/{record_id:path}")
    def get_record(
        project_id: str,
        record_id: str,
        response: Response,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        require_member(project_id, db, user)
        row = db.get(RecordRow, (project_id, record_id))
        if row is None:
            raise HTTPException(status_code=404, detail="Record not found")
        response.headers["ETag"] = f'"{row.revision}"'
        return _record_response(row)

    @app.put("/api/v1/projects/{project_id}/records/{record_id:path}")
    def write_record(
        project_id: str,
        record_id: str,
        body: dict[str, Any],
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        require_member(project_id, db, user, _EDITOR_ROLES)
        try:
            record = Record.model_validate({**body, "id": record_id})
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        row = db.get(RecordRow, (project_id, record_id))
        if row is None:
            if if_match is not None:
                raise HTTPException(status_code=412, detail="Record revision changed")
            row = RecordRow(
                project_id=project_id,
                id=record_id,
                revision=1,
                metadata_json=json.dumps(record.metadata),
                markdown=str(record.markdown),
                author_id=user.id,
            )
            db.add(row)
        else:
            if if_match is None:
                raise HTTPException(
                    status_code=428, detail="If-Match revision is required"
                )
            try:
                expected = int(if_match.strip('"'))
            except ValueError as exc:
                raise HTTPException(
                    status_code=400, detail="Invalid If-Match revision"
                ) from exc
            changed = db.execute(
                update(RecordRow)
                .where(
                    RecordRow.project_id == project_id,
                    RecordRow.id == record_id,
                    RecordRow.revision == expected,
                )
                .values(
                    revision=RecordRow.revision + 1,
                    metadata_json=json.dumps(record.metadata),
                    markdown=str(record.markdown),
                    author_id=user.id,
                    updated_at=datetime.now(UTC),
                )
            ).rowcount
            if not changed:
                db.rollback()
                raise HTTPException(status_code=412, detail="Record revision changed")
            row = db.get(RecordRow, (project_id, record_id))
        _event(db, project_id, "record.updated", {"record_id": record_id})
        db.commit()
        response.headers["ETag"] = f'"{row.revision}"'
        return _record_response(row)

    @app.delete(
        "/api/v1/projects/{project_id}/records/{record_id:path}", status_code=204
    )
    def delete_record(
        project_id: str,
        record_id: str,
        if_match: str | None = Header(default=None, alias="If-Match"),
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> Response:
        require_member(project_id, db, user, _EDITOR_ROLES)
        if if_match is None:
            raise HTTPException(status_code=428, detail="If-Match revision is required")
        try:
            expected = int(if_match.strip('"'))
        except ValueError as exc:
            raise HTTPException(
                status_code=400, detail="Invalid If-Match revision"
            ) from exc
        removed = db.execute(
            delete(RecordRow).where(
                RecordRow.project_id == project_id,
                RecordRow.id == record_id,
                RecordRow.revision == expected,
            )
        ).rowcount
        if not removed:
            raise HTTPException(status_code=412, detail="Record revision changed")
        _event(db, project_id, "record.deleted", {"record_id": record_id})
        db.commit()
        return Response(status_code=204)

    @app.post("/api/v1/projects/{project_id}/invitations", status_code=201)
    def create_invitation(
        project_id: str,
        body: InvitationCreate,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict[str, str]:
        require_member(project_id, db, user, {"owner"})
        if body.role not in {"editor", "viewer"}:
            raise HTTPException(
                status_code=422, detail="Invitation role must be editor or viewer"
            )
        token = secrets.token_urlsafe(32)
        invitation = Invitation(
            id=str(uuid4()),
            project_id=project_id,
            token_hash=_hash_token(token),
            role=body.role,
            created_by=user.id,
            expires_at=datetime.now(UTC) + timedelta(days=7),
        )
        db.add(invitation)
        db.commit()
        return {
            "url": f"{config.public_url.rstrip('/')}/invite/{token}",
            "expires_at": invitation.expires_at.isoformat(),
        }

    @app.post("/api/v1/invitations/{token}/redeem")
    def redeem_invitation(
        token: str,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict[str, str]:
        invitation = db.scalar(
            select(Invitation).where(Invitation.token_hash == _hash_token(token))
        )
        now = datetime.now(UTC)
        if invitation is None or invitation.redeemed_by or invitation.expires_at <= now:
            raise HTTPException(
                status_code=404, detail="Invitation is invalid or expired"
            )
        existing = db.get(Membership, (invitation.project_id, user.id))
        if existing is None:
            db.add(
                Membership(
                    project_id=invitation.project_id,
                    user_id=user.id,
                    role=invitation.role,
                )
            )
        invitation.redeemed_by = user.id
        db.commit()
        return {"project_id": invitation.project_id, "role": invitation.role}

    @app.get("/api/v1/projects/{project_id}/members")
    def list_members(
        project_id: str,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> list[dict[str, str]]:
        require_member(project_id, db, user)
        rows = db.execute(
            select(User, Membership.role)
            .join(Membership, Membership.user_id == User.id)
            .where(Membership.project_id == project_id)
            .order_by(Membership.joined_at)
        )
        return [
            {"id": member.id, "email": member.email, "name": member.name, "role": role}
            for member, role in rows
        ]

    @app.post("/api/v1/projects/{project_id}/runners", status_code=201)
    def register_runner(
        project_id: str,
        body: RunnerCreate,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        require_member(project_id, db, user, _EDITOR_ROLES)
        token = secrets.token_urlsafe(40)
        runner = Runner(
            id=str(uuid4()),
            project_id=project_id,
            owner_id=user.id,
            name=body.name,
            token_hash=_hash_token(token),
            capabilities_json=json.dumps(body.capabilities),
        )
        db.add(runner)
        db.commit()
        return {"id": runner.id, "name": runner.name, "token": token}

    @app.get("/api/v1/projects/{project_id}/runners")
    def list_runners(
        project_id: str,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        require_member(project_id, db, user)
        runners = db.scalars(
            select(Runner).where(
                Runner.project_id == project_id, Runner.is_active.is_(True)
            )
        )
        now = datetime.now(UTC)
        return [
            {
                "id": runner.id,
                "name": runner.name,
                "capabilities": json.loads(runner.capabilities_json),
                "online": runner.last_seen_at is not None
                and now - runner.last_seen_at < timedelta(minutes=2),
            }
            for runner in runners
        ]

    @app.delete("/api/v1/projects/{project_id}/runners/{runner_id}", status_code=204)
    def delete_runner(
        project_id: str,
        runner_id: str,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> Response:
        require_member(project_id, db, user, _EDITOR_ROLES)
        removed = db.execute(
            update(Runner)
            .where(
                Runner.id == runner_id,
                Runner.project_id == project_id,
                Runner.is_active.is_(True),
            )
            .values(is_active=False)
        ).rowcount
        if not removed:
            raise HTTPException(status_code=404, detail="Runner not found")
        _event(db, project_id, "runner.deleted", {"runner_id": runner_id})
        db.commit()
        return Response(status_code=204)

    @app.post("/api/v1/projects/{project_id}/jobs", status_code=202)
    def submit_job(
        project_id: str,
        body: JobCreate,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict[str, str]:
        require_member(project_id, db, user, _EDITOR_ROLES)
        runner = db.get(Runner, body.runner_id)
        if runner is None or runner.project_id != project_id:
            raise HTTPException(status_code=404, detail="Runner not found")
        if body.executor not in json.loads(runner.capabilities_json):
            raise HTTPException(
                status_code=409, detail="Runner does not provide this executor"
            )
        if (
            not body.command
            or not body.command[0]
            or any("\x00" in arg for arg in body.command)
        ):
            raise HTTPException(status_code=422, detail="Invalid command argv")
        job = JobRow(
            id=str(uuid4()),
            project_id=project_id,
            runner_id=runner.id,
            submitted_by=user.id,
            record_id=body.record_id,
            state="QUEUED",
            executor=body.executor,
            payload_json=body.model_dump_json(),
        )
        db.add(job)
        _event(db, project_id, "job.queued", {"job_id": job.id})
        db.commit()
        return {"id": job.id, "state": job.state}

    @app.get("/api/v1/projects/{project_id}/jobs")
    def list_jobs(
        project_id: str,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        require_member(project_id, db, user)
        rows = db.scalars(
            select(JobRow)
            .where(JobRow.project_id == project_id)
            .order_by(JobRow.updated_at.desc())
        )
        return [_job_response(row) for row in rows]

    @app.get("/api/v1/projects/{project_id}/jobs/{job_id}")
    def get_job(
        project_id: str,
        job_id: str,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        require_member(project_id, db, user)
        row = db.get(JobRow, job_id)
        if row is None or row.project_id != project_id:
            raise HTTPException(status_code=404, detail="Job not found")
        return _job_response(row)

    @app.get("/api/v1/projects/{project_id}/leaderboards")
    def list_leaderboards(
        project_id: str,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        require_member(project_id, db, user)
        configs = db.scalars(
            select(LeaderboardConfig)
            .where(LeaderboardConfig.project_id == project_id)
            .order_by(LeaderboardConfig.name)
        )
        result = {
            config.name: {
                "name": config.name,
                "source_type": config.source_type,
                "metrics": json.loads(config.metrics_json),
            }
            for config in configs
        }
        legacy_names = db.scalars(
            select(LeaderboardRun.leaderboard)
            .where(LeaderboardRun.project_id == project_id)
            .distinct()
            .order_by(LeaderboardRun.leaderboard)
        )
        for name in legacy_names:
            result.setdefault(
                name, {"name": name, "source_type": "unknown", "metrics": None}
            )
        return [result[name] for name in sorted(result)]

    @app.get("/api/v1/projects/{project_id}/leaderboards/{name}/runs")
    def list_runs(
        project_id: str,
        name: str,
        record_id: str | None = None,
        sort: str | None = None,
        ascending: bool = False,
        limit: int = Query(default=100, ge=1, le=500),
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        require_member(project_id, db, user)
        rows = db.scalars(
            select(LeaderboardRun).where(
                LeaderboardRun.project_id == project_id,
                LeaderboardRun.leaderboard == name,
            )
        )
        runs = [json.loads(row.data_json) for row in rows]
        if record_id is not None:
            runs = [run for run in runs if run.get("record_id") == record_id]
        if sort:
            runs.sort(
                key=lambda run: (
                    (run.get("metrics") or {}).get(sort) is not None,
                    (run.get("metrics") or {}).get(sort) or 0,
                ),
                reverse=not ascending,
            )
        return runs[:limit]

    @app.get("/api/v1/projects/{project_id}/sessions")
    def list_agent_sessions(
        project_id: str,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        require_member(project_id, db, user)
        rows = db.scalars(
            select(AgentSession)
            .where(
                AgentSession.project_id == project_id, AgentSession.owner_id == user.id
            )
            .order_by(AgentSession.created_at.desc())
        )
        return [_session_response(row) for row in rows]

    @app.get("/api/v1/projects/{project_id}/chats")
    def list_chats(
        project_id: str,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        require_member(project_id, db, user)
        rows = list(
            db.scalars(
                select(Chat)
                .where(Chat.project_id == project_id, Chat.owner_id == user.id)
                .order_by(Chat.updated_at.desc())
            )
        )
        sessions = db.scalars(
            select(AgentSession).where(
                AgentSession.chat_id.in_([row.id for row in rows])
            )
        ).all()
        sessions_by_chat: dict[str, list[AgentSession]] = {}
        session_by_id = {session.id: session for session in sessions}
        for session in sessions:
            sessions_by_chat.setdefault(session.chat_id, []).append(session)
        native_children: dict[str, set[tuple[str, str]]] = {}
        if sessions:
            updates = db.scalars(
                select(SessionEvent).where(
                    SessionEvent.session_id.in_(session_by_id),
                    SessionEvent.kind == "subagent_update",
                )
            )
            for event in updates:
                parent = session_by_id[event.session_id]
                payload = json.loads(event.payload_json)
                child_id = payload.get("sessionId")
                if (
                    child_id
                    and payload.get("acp_session_id") == parent.native_session_id
                ):
                    native_children.setdefault(parent.chat_id, set()).add(
                        (parent.id, child_id)
                    )
        return [
            _chat_response(
                row,
                sessions_by_chat.get(row.id, []),
                len(native_children.get(row.id, set())),
            )
            for row in rows
        ]

    @app.post("/api/v1/projects/{project_id}/chats", status_code=202)
    def create_chat(
        project_id: str,
        body: ChatCreate,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        require_member(project_id, db, user, _EDITOR_ROLES)
        runner = db.get(Runner, body.runner_id)
        if runner is None or runner.project_id != project_id:
            raise HTTPException(status_code=404, detail="Runner not found")
        if body.agent not in {"codex", "claude"}:
            raise HTTPException(status_code=422, detail="Unsupported ACP agent")
        if f"acp:{body.agent}" not in json.loads(runner.capabilities_json):
            raise HTTPException(
                status_code=409, detail="Runner does not provide this ACP agent"
            )
        chat_id, session_id, message_id = str(uuid4()), str(uuid4()), str(uuid4())
        chat = Chat(
            id=chat_id,
            project_id=project_id,
            owner_id=user.id,
            title=body.title,
            objective=body.objective,
            primary_session_id=session_id,
        )
        session = AgentSession(
            id=session_id,
            project_id=project_id,
            owner_id=user.id,
            chat_id=chat_id,
            runner_id=runner.id,
            agent=body.agent,
            status="queued",
        )
        db.add_all(
            [
                chat,
                session,
                ChatMessage(
                    id=message_id,
                    chat_id=chat_id,
                    role="user",
                    content=body.objective,
                    session_id=session_id,
                ),
            ]
        )
        _session_event(
            db,
            session_id,
            "user",
            "prompt",
            {"text": body.objective, "client_id": message_id, "message_id": message_id},
        )
        _event(db, project_id, "chat.created", {"chat_id": chat_id})
        db.commit()
        return _chat_response(chat, [session])

    @app.get("/api/v1/projects/{project_id}/chats/{chat_id}/messages")
    def list_chat_messages(
        project_id: str,
        chat_id: str,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        chat = db.get(Chat, chat_id)
        if chat is None or chat.project_id != project_id or chat.owner_id != user.id:
            raise HTTPException(status_code=404, detail="Chat not found")
        require_member(project_id, db, user)
        rows = db.scalars(
            select(ChatMessage)
            .where(ChatMessage.chat_id == chat_id)
            .order_by(ChatMessage.created_at, ChatMessage.id)
        )
        return [_chat_message_response(row) for row in rows]

    @app.delete("/api/v1/projects/{project_id}/chats/{chat_id}", status_code=204)
    def delete_chat(
        project_id: str,
        chat_id: str,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> Response:
        require_member(project_id, db, user, _EDITOR_ROLES)
        chat = db.get(Chat, chat_id)
        if chat is None or chat.project_id != project_id or chat.owner_id != user.id:
            raise HTTPException(status_code=404, detail="Chat not found")
        sessions = db.scalars(
            select(AgentSession)
            .where(AgentSession.chat_id == chat_id)
            .with_for_update()
        ).all()
        if any(
            session.status not in {"completed", "failed", "cancelled"}
            for session in sessions
        ):
            raise HTTPException(
                status_code=409,
                detail="Cancel or finish all agent sessions before deleting this chat",
            )
        session_ids = [session.id for session in sessions]
        if session_ids:
            db.execute(
                delete(SessionEvent).where(SessionEvent.session_id.in_(session_ids))
            )
        db.execute(delete(AgentSession).where(AgentSession.chat_id == chat_id))
        db.execute(delete(ChatMessage).where(ChatMessage.chat_id == chat_id))
        db.delete(chat)
        _event(db, project_id, "chat.deleted", {"chat_id": chat_id})
        db.commit()
        return Response(status_code=204)

    @app.post("/api/v1/projects/{project_id}/chats/{chat_id}/messages", status_code=202)
    def prompt_chat(
        project_id: str,
        chat_id: str,
        body: ChatPrompt,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict[str, str]:
        require_member(project_id, db, user, _EDITOR_ROLES)
        chat = db.get(Chat, chat_id)
        if chat is None or chat.project_id != project_id or chat.owner_id != user.id:
            raise HTTPException(status_code=404, detail="Chat not found")
        target_session_id = body.session_id or chat.primary_session_id
        session = db.get(AgentSession, target_session_id)
        if (
            session is None
            or session.chat_id != chat_id
            or session.owner_id != user.id
            or session.status not in {"queued", "starting", "active"}
        ):
            raise HTTPException(
                status_code=409, detail="Agent session is not active in this chat"
            )
        message_id = str(uuid4())
        db.add(
            ChatMessage(
                id=message_id,
                chat_id=chat_id,
                role="user",
                content=body.text,
                session_id=session.id,
            )
        )
        _session_event(
            db,
            session.id,
            "user",
            "prompt",
            {
                "text": body.text,
                "client_id": body.client_id or message_id,
                "message_id": message_id,
            },
        )
        chat.updated_at = datetime.now(UTC)
        db.commit()
        return {"id": message_id, "status": "queued"}

    @app.post("/api/v1/projects/{project_id}/sessions", status_code=202)
    def create_agent_session(
        project_id: str,
        body: SessionCreate,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict[str, str]:
        require_member(project_id, db, user, _EDITOR_ROLES)
        runner = db.get(Runner, body.runner_id)
        if runner is None or runner.project_id != project_id:
            raise HTTPException(status_code=404, detail="Runner not found")
        if body.agent not in {"codex", "claude"}:
            raise HTTPException(status_code=422, detail="Unsupported ACP agent")
        if f"acp:{body.agent}" not in json.loads(runner.capabilities_json):
            raise HTTPException(
                status_code=409, detail="Runner does not provide this ACP agent"
            )
        session = AgentSession(
            id=str(uuid4()),
            project_id=project_id,
            runner_id=runner.id,
            owner_id=user.id,
            agent=body.agent,
            status="queued",
        )
        db.add(session)
        _event(db, project_id, "session.queued", {"session_id": session.id})
        db.commit()
        return {"id": session.id, "status": session.status}

    @app.get("/api/v1/projects/{project_id}/sessions/{session_id}/events")
    def list_session_events(
        project_id: str,
        session_id: str,
        after: int = 0,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        require_member(project_id, db, user)
        session = db.get(AgentSession, session_id)
        if (
            session is None
            or session.project_id != project_id
            or session.owner_id != user.id
        ):
            raise HTTPException(status_code=404, detail="Session not found")
        rows = db.scalars(
            select(SessionEvent)
            .where(SessionEvent.session_id == session_id, SessionEvent.id > after)
            .order_by(SessionEvent.id)
            .limit(500)
        )
        return [
            {
                "id": row.id,
                "source": row.source,
                "kind": row.kind,
                "payload": json.loads(row.payload_json),
                "created_at": row.created_at.isoformat(),
            }
            for row in rows
        ]

    @app.get("/api/v1/projects/{project_id}/sessions/{session_id}/events/stream")
    def stream_session_events(
        project_id: str,
        session_id: str,
        request: Request,
        after: int = 0,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> StreamingResponse:
        require_member(project_id, db, user)
        session = db.get(AgentSession, session_id)
        if (
            session is None
            or session.project_id != project_id
            or session.owner_id != user.id
        ):
            raise HTTPException(status_code=404, detail="Session not found")

        async def events():
            cursor = max(after, int(request.headers.get("last-event-id", 0) or 0))
            while not await request.is_disconnected():
                rows = db.scalars(
                    select(SessionEvent)
                    .where(
                        SessionEvent.session_id == session_id,
                        SessionEvent.id > cursor,
                    )
                    .order_by(SessionEvent.id)
                    .limit(100)
                )
                found = list(rows)
                for row in found:
                    cursor = row.id
                    data = json.dumps(
                        {
                            "source": row.source,
                            "kind": row.kind,
                            "payload": json.loads(row.payload_json),
                        }
                    )
                    yield f"id: {row.id}\ndata: {data}\n\n"
                if not found:
                    yield ": keep-alive\n\n"
                    await __import__("asyncio").sleep(0.5)

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post(
        "/api/v1/projects/{project_id}/sessions/{session_id}/prompt", status_code=202
    )
    def prompt_session(
        project_id: str,
        session_id: str,
        body: SessionPrompt,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict[str, str]:
        require_member(project_id, db, user, _EDITOR_ROLES)
        session = db.get(AgentSession, session_id)
        if (
            session is None
            or session.project_id != project_id
            or session.owner_id != user.id
        ):
            raise HTTPException(status_code=404, detail="Session not found")
        _lock_session_events(db, session_id)
        db.refresh(session)
        if session.status not in {"queued", "starting", "active"}:
            raise HTTPException(status_code=409, detail="Session is not active")
        _session_event(
            db,
            session_id,
            "user",
            "prompt",
            {"text": body.text, "client_id": body.client_id},
        )
        db.commit()
        return {"status": "queued"}

    @app.post(
        "/api/v1/projects/{project_id}/sessions/{session_id}/cancel", status_code=202
    )
    def cancel_session(
        project_id: str,
        session_id: str,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict[str, str]:
        require_member(project_id, db, user, _EDITOR_ROLES)
        session = db.get(AgentSession, session_id)
        if (
            session is None
            or session.project_id != project_id
            or session.owner_id != user.id
        ):
            raise HTTPException(status_code=404, detail="Session not found")
        _lock_session_events(db, session_id)
        db.refresh(session)
        if session.status == "queued":
            cancelled = db.execute(
                update(AgentSession)
                .where(AgentSession.id == session_id, AgentSession.status == "queued")
                .values(status="cancelled", updated_at=datetime.now(UTC))
            ).rowcount
            if cancelled:
                _event(
                    db,
                    project_id,
                    "session.updated",
                    {"session_id": session.id, "status": "cancelled"},
                )
                db.commit()
                return {"status": "cancelled"}
            db.refresh(session)
        if session.status in {"completed", "failed", "cancelled", "cancel_requested"}:
            raise HTTPException(status_code=409, detail="Session is not active")
        _session_event(db, session_id, "user", "cancel", {})
        session.status = "cancel_requested"
        db.commit()
        return {"status": session.status}

    @app.post(
        "/api/v1/projects/{project_id}/sessions/{session_id}/subagents/"
        "{native_session_id}/cancel",
        status_code=202,
    )
    def cancel_native_subagent(
        project_id: str,
        session_id: str,
        native_session_id: str,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict[str, str]:
        require_member(project_id, db, user, _EDITOR_ROLES)
        session = db.get(AgentSession, session_id)
        if (
            session is None
            or session.project_id != project_id
            or session.owner_id != user.id
            or session.status not in {"starting", "active"}
        ):
            raise HTTPException(status_code=404, detail="Session not found")
        updates = db.scalars(
            select(SessionEvent)
            .where(
                SessionEvent.session_id == session_id,
                SessionEvent.kind == "subagent_update",
            )
            .order_by(SessionEvent.id)
        )
        can_cancel = False
        for event in updates:
            payload = json.loads(event.payload_json)
            if (
                payload.get("acp_session_id") != session.native_session_id
                or payload.get("sessionId") != native_session_id
                or "capabilities" not in payload
            ):
                continue
            capabilities = payload.get("capabilities") or {}
            can_cancel = isinstance(capabilities.get("cancel"), dict)
        if not can_cancel:
            raise HTTPException(
                status_code=409,
                detail="This native subagent does not advertise cancellation",
            )
        _session_event(
            db,
            session_id,
            "user",
            "native_child_cancel",
            {"acp_session_id": native_session_id},
        )
        db.commit()
        return {"status": "cancel_requested"}

    @app.post(
        "/api/v1/projects/{project_id}/sessions/{session_id}/permissions/{permission_id}",
        status_code=202,
    )
    def decide_permission(
        project_id: str,
        session_id: str,
        permission_id: str,
        body: PermissionDecision,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict[str, str]:
        require_member(project_id, db, user, _EDITOR_ROLES)
        session = db.get(AgentSession, session_id)
        if (
            session is None
            or session.project_id != project_id
            or session.owner_id != user.id
        ):
            raise HTTPException(status_code=404, detail="Session not found")
        if body.decision not in {"allow", "deny"}:
            raise HTTPException(
                status_code=422, detail="Decision must be allow or deny"
            )
        _lock_session_events(db, session_id)
        permission_events = db.scalars(
            select(SessionEvent.payload_json).where(
                SessionEvent.session_id == session_id,
                SessionEvent.source == "agent",
                SessionEvent.kind == "permission_request",
            )
        )
        if not any(
            json.loads(payload).get("permission_id") == permission_id
            for payload in permission_events
        ):
            raise HTTPException(status_code=404, detail="Permission request not found")
        decision_events = db.scalars(
            select(SessionEvent.payload_json).where(
                SessionEvent.session_id == session_id,
                SessionEvent.source == "user",
                SessionEvent.kind == "permission_response",
            )
        )
        if any(
            json.loads(payload).get("permission_id") == permission_id
            for payload in decision_events
        ):
            raise HTTPException(
                status_code=409, detail="Permission was already decided"
            )
        _session_event(
            db,
            session_id,
            "user",
            "permission_response",
            {"permission_id": permission_id, "decision": body.decision},
        )
        db.commit()
        return {"status": "submitted"}

    @app.post("/api/v1/runner/heartbeat")
    def runner_heartbeat(
        body: dict[str, Any],
        runner: Runner = Depends(current_runner),
        db: Session = Depends(get_db),
    ) -> dict[str, str]:
        runner.last_seen_at = datetime.now(UTC)
        runner.capabilities_json = json.dumps(body.get("capabilities", []))
        db.commit()
        return {"status": "ok"}

    @app.get("/api/v1/runner/projects/{project_id}/records")
    def runner_list_records(
        project_id: str,
        runner: Runner = Depends(current_runner),
        db: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        if runner.project_id != project_id:
            raise HTTPException(
                status_code=403, detail="Runner is not registered to this project"
            )
        rows = db.scalars(
            select(RecordRow)
            .where(RecordRow.project_id == project_id)
            .order_by(RecordRow.id)
        )
        return [_record_response(row) for row in rows]

    @app.get("/api/v1/runner/projects/{project_id}/records/{record_id:path}")
    def runner_get_record(
        project_id: str,
        record_id: str,
        response: Response,
        runner: Runner = Depends(current_runner),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        if runner.project_id != project_id:
            raise HTTPException(
                status_code=403, detail="Runner is not registered to this project"
            )
        row = db.get(RecordRow, (project_id, record_id))
        if row is None:
            raise HTTPException(status_code=404, detail="Record not found")
        response.headers["ETag"] = f'"{row.revision}"'
        return _record_response(row)

    @app.put("/api/v1/runner/projects/{project_id}/records/{record_id:path}")
    def runner_write_record(
        project_id: str,
        record_id: str,
        body: dict[str, Any],
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
        runner: Runner = Depends(current_runner),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        if runner.project_id != project_id:
            raise HTTPException(
                status_code=403, detail="Runner is not registered to this project"
            )
        try:
            record = Record.model_validate({**body, "id": record_id})
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        row = db.get(RecordRow, (project_id, record_id))
        if row is None:
            if if_match is not None:
                raise HTTPException(status_code=412, detail="Record revision changed")
            row = RecordRow(
                project_id=project_id,
                id=record_id,
                revision=1,
                metadata_json=json.dumps(record.metadata),
                markdown=str(record.markdown),
                author_id=runner.owner_id,
            )
            db.add(row)
        else:
            if if_match is None:
                raise HTTPException(
                    status_code=428, detail="If-Match revision is required"
                )
            try:
                expected = int(if_match.strip('"'))
            except ValueError as exc:
                raise HTTPException(
                    status_code=400, detail="Invalid If-Match revision"
                ) from exc
            changed = db.execute(
                update(RecordRow)
                .where(
                    RecordRow.project_id == project_id,
                    RecordRow.id == record_id,
                    RecordRow.revision == expected,
                )
                .values(
                    revision=RecordRow.revision + 1,
                    metadata_json=json.dumps(record.metadata),
                    markdown=str(record.markdown),
                    author_id=runner.owner_id,
                    updated_at=datetime.now(UTC),
                )
            ).rowcount
            if not changed:
                db.rollback()
                raise HTTPException(status_code=412, detail="Record revision changed")
            row = db.get(RecordRow, (project_id, record_id))
        _event(db, project_id, "record.updated", {"record_id": record_id})
        db.commit()
        response.headers["ETag"] = f'"{row.revision}"'
        return _record_response(row)

    @app.delete(
        "/api/v1/runner/projects/{project_id}/records/{record_id:path}", status_code=204
    )
    def runner_delete_record(
        project_id: str,
        record_id: str,
        if_match: str | None = Header(default=None, alias="If-Match"),
        runner: Runner = Depends(current_runner),
        db: Session = Depends(get_db),
    ) -> Response:
        if runner.project_id != project_id:
            raise HTTPException(
                status_code=403, detail="Runner is not registered to this project"
            )
        if if_match is None:
            raise HTTPException(status_code=428, detail="If-Match revision is required")
        try:
            expected = int(if_match.strip('"'))
        except ValueError as exc:
            raise HTTPException(
                status_code=400, detail="Invalid If-Match revision"
            ) from exc
        removed = db.execute(
            delete(RecordRow).where(
                RecordRow.project_id == project_id,
                RecordRow.id == record_id,
                RecordRow.revision == expected,
            )
        ).rowcount
        if not removed:
            raise HTTPException(status_code=412, detail="Record revision changed")
        _event(db, project_id, "record.deleted", {"record_id": record_id})
        db.commit()
        return Response(status_code=204)

    @app.post("/api/v1/runner/leaderboards/sync")
    def sync_leaderboard(
        body: LeaderboardSync,
        runner: Runner = Depends(current_runner),
        db: Session = Depends(get_db),
    ) -> dict[str, int]:
        db.execute(
            delete(LeaderboardRun).where(
                LeaderboardRun.project_id == runner.project_id,
                LeaderboardRun.leaderboard == body.name,
            )
        )
        for run in body.runs:
            run_id = run.get("id")
            if not isinstance(run_id, str) or not run_id:
                continue
            db.add(
                LeaderboardRun(
                    project_id=runner.project_id,
                    leaderboard=body.name,
                    run_id=run_id,
                    data_json=json.dumps(run, default=str),
                )
            )
        db.commit()
        return {"runs": len(body.runs)}

    @app.post("/api/v1/runner/leaderboards/sync-all")
    def sync_leaderboards(
        body: LeaderboardsSync,
        runner: Runner = Depends(current_runner),
        db: Session = Depends(get_db),
    ) -> dict[str, int]:
        names = set(body.names)
        if len({item.name for item in body.items}) != len(body.items) or any(
            item.name not in names for item in body.items
        ):
            raise HTTPException(422, "Synced leaderboard names must be in the manifest")
        db.query(LeaderboardConfig).filter(
            LeaderboardConfig.project_id == runner.project_id,
            LeaderboardConfig.name.not_in(names),
        ).delete(synchronize_session=False)
        db.query(LeaderboardRun).filter(
            LeaderboardRun.project_id == runner.project_id,
            LeaderboardRun.leaderboard.not_in(names),
        ).delete(synchronize_session=False)
        run_count = 0
        for name in names:
            config = db.scalar(
                select(LeaderboardConfig).where(
                    LeaderboardConfig.project_id == runner.project_id,
                    LeaderboardConfig.name == name,
                )
            )
            if config is None:
                config = LeaderboardConfig(
                    id=str(uuid4()),
                    project_id=runner.project_id,
                    name=name,
                    source_type="unknown",
                )
                db.add(config)
        for item in body.items:
            config = db.scalar(
                select(LeaderboardConfig).where(
                    LeaderboardConfig.project_id == runner.project_id,
                    LeaderboardConfig.name == item.name,
                )
            )
            assert config is not None
            source_changed = config.source_type != item.source_type
            config.source_type = item.source_type
            config.metrics_json = json.dumps(
                [
                    metric.model_dump(mode="json", exclude_none=True)
                    for metric in item.metrics
                ]
                if item.metrics is not None
                else None
            )
            if item.runs is None:
                if source_changed:
                    db.query(LeaderboardRun).filter(
                        LeaderboardRun.project_id == runner.project_id,
                        LeaderboardRun.leaderboard == item.name,
                    ).delete(synchronize_session=False)
                continue
            db.query(LeaderboardRun).filter(
                LeaderboardRun.project_id == runner.project_id,
                LeaderboardRun.leaderboard == item.name,
            ).delete(synchronize_session=False)
            for run in item.runs:
                run_id = run.get("id")
                if not isinstance(run_id, str) or not run_id:
                    continue
                db.add(
                    LeaderboardRun(
                        project_id=runner.project_id,
                        leaderboard=item.name,
                        run_id=run_id,
                        data_json=json.dumps(run, default=str),
                    )
                )
                run_count += 1
        db.commit()
        return {"leaderboards": len(names), "runs": run_count}

    @app.post("/api/v1/runner/tasks/claim")
    def claim_runner_task(
        runner: Runner = Depends(current_runner), db: Session = Depends(get_db)
    ) -> dict[str, Any] | None:
        runner.last_seen_at = datetime.now(UTC)
        job = db.scalar(
            select(JobRow)
            .where(
                JobRow.runner_id == runner.id,
                or_(
                    JobRow.state == "QUEUED",
                    (JobRow.state == "DISPATCHED")
                    & (JobRow.lease_until < datetime.now(UTC)),
                ),
            )
            .order_by(JobRow.updated_at)
        )
        if job is not None:
            claimed = db.execute(
                update(JobRow)
                .where(
                    JobRow.id == job.id,
                    or_(
                        JobRow.state == "QUEUED",
                        (JobRow.state == "DISPATCHED")
                        & (JobRow.lease_until < datetime.now(UTC)),
                    ),
                )
                .values(
                    state="DISPATCHED",
                    lease_until=datetime.now(UTC) + timedelta(minutes=1),
                    updated_at=datetime.now(UTC),
                )
            ).rowcount
            if claimed:
                db.commit()
                return {
                    "kind": "job",
                    "id": job.id,
                    "payload": json.loads(job.payload_json),
                }
            db.rollback()
        session = db.scalar(
            select(AgentSession)
            .where(AgentSession.runner_id == runner.id, AgentSession.status == "queued")
            .order_by(AgentSession.created_at)
        )
        if session is None:
            db.commit()
            return None
        claimed = db.execute(
            update(AgentSession)
            .where(AgentSession.id == session.id, AgentSession.status == "queued")
            .values(status="starting", updated_at=datetime.now(UTC))
        ).rowcount
        if not claimed:
            db.rollback()
            return None
        db.commit()
        return {
            "kind": "agent_session",
            "id": session.id,
            "project_id": session.project_id,
            "chat_id": session.chat_id,
            "parent_session_id": session.parent_session_id,
            "task": session.task,
            "agent": session.agent,
        }

    @app.post("/api/v1/runner/jobs/{job_id}/result")
    def report_job(
        job_id: str,
        body: JobUpdate,
        runner: Runner = Depends(current_runner),
        db: Session = Depends(get_db),
    ) -> dict[str, str]:
        job = db.get(JobRow, job_id)
        if job is None or job.runner_id != runner.id:
            raise HTTPException(status_code=404, detail="Job not found")
        job.state = body.state
        job.payload_json = json.dumps(
            {**json.loads(job.payload_json), "result": body.result}
        )
        job.updated_at = datetime.now(UTC)
        job.lease_until = None
        _event(
            db, job.project_id, "job.updated", {"job_id": job.id, "state": job.state}
        )
        db.commit()
        return {"id": job.id, "state": job.state}

    @app.get("/api/v1/runner/jobs/active")
    def active_runner_jobs(
        runner: Runner = Depends(current_runner),
        db: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        rows = db.scalars(
            select(JobRow).where(
                JobRow.runner_id == runner.id,
                JobRow.state.in_(["QUEUED", "DISPATCHED", "ACTIVE", "RUNNING"]),
            )
        )
        return [_job_response(row) for row in rows]

    @app.post("/api/v1/runner/sessions/{session_id}/result")
    def report_session(
        session_id: str,
        body: SessionUpdate,
        runner: Runner = Depends(current_runner),
        db: Session = Depends(get_db),
    ) -> dict[str, str]:
        session = db.get(AgentSession, session_id)
        if session is None or session.runner_id != runner.id:
            raise HTTPException(status_code=404, detail="Session not found")
        _lock_session_events(db, session_id)
        db.refresh(session)
        transitions = {
            "starting": {"active", "failed", "cancelled"},
            "active": {"active", "completed", "failed", "cancelled"},
            "cancel_requested": {"active", "cancelled", "failed"},
        }
        if body.status not in transitions.get(session.status, set()):
            raise HTTPException(status_code=409, detail="Invalid session state change")
        session.status = body.status
        session.native_session_id = body.native_session_id
        session.worktree_path = body.worktree_path
        session.updated_at = datetime.now(UTC)
        _event(
            db,
            session.project_id,
            "session.updated",
            {"session_id": session.id, "status": session.status},
        )
        db.commit()
        return {"id": session.id, "status": session.status}

    @app.get("/api/v1/runner/sessions/{session_id}/inbox")
    def runner_session_inbox(
        session_id: str,
        after: int = 0,
        runner: Runner = Depends(current_runner),
        db: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        session = db.get(AgentSession, session_id)
        if session is None or session.runner_id != runner.id:
            raise HTTPException(status_code=404, detail="Session not found")
        rows = db.scalars(
            select(SessionEvent)
            .where(
                SessionEvent.session_id == session_id,
                SessionEvent.source == "user",
                SessionEvent.id > after,
            )
            .order_by(SessionEvent.id)
            .limit(100)
        )
        return [
            {"id": row.id, "kind": row.kind, "payload": json.loads(row.payload_json)}
            for row in rows
        ]

    @app.post("/api/v1/runner/sessions/{session_id}/events", status_code=201)
    def runner_session_event(
        session_id: str,
        body: SessionEventCreate,
        runner: Runner = Depends(current_runner),
        db: Session = Depends(get_db),
    ) -> dict[str, int]:
        session = db.get(AgentSession, session_id)
        if session is None or session.runner_id != runner.id:
            raise HTTPException(status_code=404, detail="Session not found")
        event = _session_event(db, session_id, "agent", body.kind, body.payload)
        db.commit()
        return {"id": event.id}

    @app.post("/api/v1/runner/sessions/{session_id}/chat-message", status_code=201)
    def runner_chat_message(
        session_id: str,
        body: ChatMessageCreate,
        runner: Runner = Depends(current_runner),
        db: Session = Depends(get_db),
    ) -> dict[str, str]:
        session = db.get(AgentSession, session_id)
        if session is None or session.runner_id != runner.id:
            raise HTTPException(status_code=404, detail="Session not found")
        if session.chat_id is None:
            return {"status": "ignored"}
        message = ChatMessage(
            id=str(uuid4()),
            chat_id=session.chat_id,
            role="assistant",
            content=body.content,
            session_id=session_id,
        )
        db.add(message)
        chat = db.get(Chat, session.chat_id)
        if chat:
            chat.updated_at = datetime.now(UTC)
        db.commit()
        return {"id": message.id}

    @app.post("/api/v1/runner/sessions/{session_id}/children", status_code=202)
    def spawn_child_session(
        session_id: str,
        body: ChildSessionCreate,
        runner: Runner = Depends(current_runner),
        db: Session = Depends(get_db),
    ) -> dict[str, str]:
        parent = db.get(AgentSession, session_id)
        if parent is None or parent.runner_id != runner.id:
            raise HTTPException(status_code=404, detail="Parent session not found")
        if parent.chat_id is None:
            raise HTTPException(
                status_code=409, detail="Session is not attached to a chat"
            )
        if parent.status not in {"starting", "active"}:
            raise HTTPException(status_code=409, detail="Parent session is not active")
        if body.agent not in {"codex", "claude"}:
            raise HTTPException(status_code=422, detail="Unsupported ACP agent")
        if f"acp:{body.agent}" not in json.loads(runner.capabilities_json):
            raise HTTPException(
                status_code=409, detail="Runner does not provide this ACP agent"
            )
        child = AgentSession(
            id=str(uuid4()),
            project_id=parent.project_id,
            owner_id=parent.owner_id,
            chat_id=parent.chat_id,
            parent_session_id=parent.id,
            task=body.task,
            runner_id=runner.id,
            agent=body.agent,
            status="queued",
        )
        db.add(child)
        _session_event(
            db,
            child.id,
            "user",
            "prompt",
            {"text": body.task, "client_id": str(uuid4())},
        )
        chat = db.get(Chat, parent.chat_id)
        if chat:
            chat.updated_at = datetime.now(UTC)
        _event(
            db,
            parent.project_id,
            "session.queued",
            {"session_id": child.id, "chat_id": parent.chat_id},
        )
        db.commit()
        return {"id": child.id, "status": child.status}

    @app.get("/api/v1/projects/{project_id}/events")
    def list_events(
        project_id: str,
        after: int = 0,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        require_member(project_id, db, user)
        rows = db.scalars(
            select(Event)
            .where(Event.project_id == project_id, Event.id > after)
            .order_by(Event.id)
            .limit(500)
        )
        return [
            {
                "id": row.id,
                "kind": row.kind,
                "payload": json.loads(row.payload_json),
                "created_at": row.created_at.isoformat(),
            }
            for row in rows
        ]

    @app.get("/api/v1/projects/{project_id}/events/stream")
    def stream_events(
        project_id: str,
        request: Request,
        after: int = 0,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> StreamingResponse:
        require_member(project_id, db, user)

        async def events():
            cursor = after
            while not await request.is_disconnected():
                rows = db.scalars(
                    select(Event)
                    .where(Event.project_id == project_id, Event.id > cursor)
                    .order_by(Event.id)
                    .limit(100)
                )
                found = list(rows)
                for row in found:
                    cursor = row.id
                    data = json.dumps(
                        {"kind": row.kind, "payload": json.loads(row.payload_json)}
                    )
                    yield f"id: {row.id}\ndata: {data}\n\n"
                if not found:
                    yield ": keep-alive\n\n"
                    await __import__("asyncio").sleep(2)

        return StreamingResponse(events(), media_type="text/event-stream")

    return app


def _record_response(row: RecordRow) -> dict[str, Any]:
    return {
        **json.loads(row.metadata_json),
        "id": row.id,
        "markdown": row.markdown,
        "revision": row.revision,
        "updated_at": row.updated_at.isoformat(),
        "author_id": row.author_id,
    }


def _job_response(row: JobRow) -> dict[str, Any]:
    payload = json.loads(row.payload_json)
    return {
        "id": row.id,
        "record_id": row.record_id,
        "runner_id": row.runner_id,
        "submitted_by": row.submitted_by,
        "executor": row.executor,
        "command": payload.get("command", []),
        "state": row.state,
        "result": payload.get("result", {}),
        "updated_at": row.updated_at.isoformat(),
    }


def _session_response(row: AgentSession) -> dict[str, Any]:
    return {
        "id": row.id,
        "agent": row.agent,
        "runner_id": row.runner_id,
        "status": row.status,
        "native_session_id": row.native_session_id,
        "worktree_path": row.worktree_path,
        "parent_session_id": row.parent_session_id,
        "task": row.task,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
    }


def _chat_response(
    row: Chat,
    sessions: list[AgentSession],
    native_subagent_count: int = 0,
) -> dict[str, Any]:
    return {
        "id": row.id,
        "title": row.title,
        "objective": row.objective,
        "primary_session_id": row.primary_session_id,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
        "sessions": [_session_response(session) for session in sessions],
        "native_subagent_count": native_subagent_count,
    }


def _chat_message_response(row: ChatMessage) -> dict[str, Any]:
    return {
        "id": row.id,
        "role": row.role,
        "content": row.content,
        "session_id": row.session_id,
        "created_at": row.created_at.isoformat(),
    }


app = create_app()
