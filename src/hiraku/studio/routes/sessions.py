"""Session creation, prompts, cancellation and permissions"""

from __future__ import annotations

import csv
import difflib
import json
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..api_dependencies import (
    current_user,
    get_db,
    require_member,
)
from ..api_events import add_project_event as _event
from ..api_events import add_session_event as _session_event
from ..api_events import lock_session_events as _lock_session_events
from ..api_events import stream_events as _event_stream
from ..api_responses import session_response as _session_response
from ..api_schemas import (
    ElicitationDecision,
    PermissionDecision,
    PromptCancellation,
    SessionConfigOption,
    SessionCreate,
    SessionPrompt,
)
from ..database import (
    AgentSession,
    ProjectRow,
    SessionEvent,
    User,
)

router = APIRouter(tags=["sessions"])
_EDITOR_ROLES = {"owner", "editor"}


def _session_artifact_root(project_root: str, worktree_path: str | None) -> Path | None:
    if not worktree_path:
        return None
    root = Path(project_root).resolve()
    worktree = Path(worktree_path).resolve()
    return worktree if worktree != root and worktree.is_relative_to(root) else None


def _session_artifact_file(root: Path, relative_path: str) -> Path | None:
    candidate = root / relative_path
    if any(part.startswith(".") for part in Path(relative_path).parts):
        return None
    if candidate.is_symlink():
        return None
    try:
        path = candidate.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    return path if path.is_relative_to(root) and path.is_file() else None


def _session_changed_files(root: Path) -> list[str]:
    try:
        top_level = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--show-toplevel"],
            check=False,
            capture_output=True,
            text=True,
            timeout=2,
        )
        if top_level.returncode or Path(top_level.stdout.strip()).resolve() != root:
            return []
        status = subprocess.run(
            [
                "git",
                "-C",
                str(root),
                "status",
                "--porcelain=v1",
                "-z",
                "--untracked-files=all",
            ],
            check=False,
            capture_output=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if status.returncode:
        return []

    paths = []
    entries = status.stdout.split(b"\0")
    index = 0
    while index < len(entries):
        entry = entries[index]
        index += 1
        if len(entry) < 4:
            continue
        paths.append(os.fsdecode(entry[3:]))
        if any(code in entry[:2] for code in (b"R", b"C")):
            index += 1
    return paths


def _session_diff_base(project_root: Path, worktree: Path) -> str | None:
    try:
        project_head = subprocess.run(
            ["git", "-C", str(project_root), "rev-parse", "HEAD"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if project_head.returncode:
            return None
        result = subprocess.run(
            [
                "git",
                "-C",
                str(worktree),
                "merge-base",
                project_head.stdout.strip(),
                "HEAD",
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def _session_diff_paths(worktree: Path, base: str) -> list[str]:
    try:
        result = subprocess.run(
            ["git", "-C", str(worktree), "diff", "--name-only", "-z", base],
            check=False,
            capture_output=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if result.returncode:
        return []
    paths = set()
    for entry in result.stdout.split(b"\0"):
        path = os.fsdecode(entry)
        if entry and not any(part.startswith(".") for part in Path(path).parts):
            paths.add(path)
    paths.update(_session_changed_files(worktree))
    return sorted(
        path
        for path in paths
        if not any(part.startswith(".") for part in Path(path).parts)
    )


def _session_diff_lines(base: str, root: Path, relative_path: str) -> dict[str, Any]:
    path = Path(relative_path)
    if path.is_absolute() or any(
        part in {"..", "."} or part.startswith(".") for part in path.parts
    ):
        raise HTTPException(status_code=404, detail="Changed file not found")
    current = root / path
    if any(
        (root / Path(*path.parts[:index])).is_symlink()
        for index in range(1, len(path.parts) + 1)
    ):
        raise HTTPException(status_code=404, detail="Changed file not found")
    try:
        resolved = current.resolve(strict=False)
        if not resolved.is_relative_to(root) or (
            current.exists() and not current.is_file()
        ):
            raise HTTPException(status_code=404, detail="Changed file not found")
        # shortcut: cap diffs at 512 KiB, stream files when larger diffs are needed.
        if current.exists() and current.stat().st_size > 512 * 1024:
            raise HTTPException(
                status_code=413, detail="Changed file is too large to diff"
            )
        new_bytes = current.read_bytes() if current.exists() else b""
        old_size = subprocess.run(
            ["git", "-C", str(root), "cat-file", "-s", f"{base}:{relative_path}"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if old_size.returncode == 0 and int(old_size.stdout) > 512 * 1024:
            raise HTTPException(
                status_code=413, detail="Changed file is too large to diff"
            )
        old_result = subprocess.run(
            ["git", "-C", str(root), "show", f"{base}:{relative_path}"],
            check=False,
            capture_output=True,
            timeout=5,
        )
        old_bytes = old_result.stdout if old_result.returncode == 0 else b""
        old_text = old_bytes.decode("utf-8")
        new_text = new_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return {
            "path": relative_path,
            "binary": True,
            "additions": 0,
            "deletions": 0,
            "lines": [],
        }
    except OSError as exc:
        raise HTTPException(status_code=404, detail="Changed file not found") from exc
    except subprocess.SubprocessError as exc:
        raise HTTPException(
            status_code=503, detail="Could not read the worktree diff"
        ) from exc
    unified = difflib.unified_diff(
        old_text.splitlines(), new_text.splitlines(), n=3, lineterm=""
    )
    lines = []
    additions = deletions = 0
    for index, line in enumerate(unified):
        if index < 2 or line.startswith("@@"):
            continue
        if line.startswith("+"):
            additions += 1
            lines.append({"kind": "added", "text": line[1:]})
        elif line.startswith("-"):
            deletions += 1
            lines.append({"kind": "removed", "text": line[1:]})
        else:
            lines.append(
                {"kind": "context", "text": line[1:] if line.startswith(" ") else line}
            )
    return {
        "path": relative_path,
        "additions": additions,
        "deletions": deletions,
        "lines": lines,
    }


@router.get("/api/v1/projects/{project_id}/sessions/{session_id}/diff")
def get_session_diff(
    project_id: str,
    session_id: str,
    path: str | None = Query(default=None, max_length=4096),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any] | list[dict[str, str]]:
    require_member(project_id, db, user)
    session = db.get(AgentSession, session_id)
    project = db.get(ProjectRow, project_id)
    if (
        session is None
        or session.project_id != project_id
        or session.owner_id != user.id
        or project is None
    ):
        raise HTTPException(status_code=404, detail="Session not found")
    root = _session_artifact_root(project.root_path, session.worktree_path)
    if root is None or not root.is_dir():
        if path is not None:
            raise HTTPException(status_code=404, detail="Changed file not found")
        return []
    base = _session_diff_base(Path(project.root_path).resolve(), root)
    if base is None:
        raise HTTPException(
            status_code=409, detail="Could not find the worktree base revision"
        )
    paths = _session_diff_paths(root, base)
    if path is None:
        return [{"path": item} for item in paths]
    if path not in paths:
        raise HTTPException(status_code=404, detail="Changed file not found")
    return _session_diff_lines(base, root, path)


def _session_tree_directory(root: Path, relative_path: str) -> Path | None:
    parts = Path(relative_path).parts if relative_path not in {"", "."} else ()
    if any(part.startswith(".") for part in parts):
        return None
    candidate = root.joinpath(*parts)
    if any(
        (root / Path(*parts[:index])).is_symlink() for index in range(1, len(parts) + 1)
    ):
        return None
    try:
        directory = candidate.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    return directory if directory.is_relative_to(root) and directory.is_dir() else None


_SESSION_ARTIFACTS = {
    ".png": ("image", "image/png"),
    ".jpg": ("image", "image/jpeg"),
    ".jpeg": ("image", "image/jpeg"),
    ".gif": ("image", "image/gif"),
    ".webp": ("image", "image/webp"),
    ".csv": ("table", "text/csv"),
    ".tsv": ("table", "text/tab-separated-values"),
    ".json": ("data", "application/json"),
    ".md": ("document", "text/markdown"),
}


@router.get("/api/v1/projects/{project_id}/sessions")
def list_agent_sessions(
    project_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    require_member(project_id, db, user)
    rows = db.scalars(
        select(AgentSession)
        .where(AgentSession.project_id == project_id, AgentSession.owner_id == user.id)
        .order_by(AgentSession.created_at.desc())
    )
    return [_session_response(row) for row in rows]


@router.get("/api/v1/projects/{project_id}/sessions/{session_id}/artifacts")
def list_session_artifacts(
    project_id: str,
    session_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    require_member(project_id, db, user)
    session = db.get(AgentSession, session_id)
    project = db.get(ProjectRow, project_id)
    if (
        session is None
        or session.project_id != project_id
        or session.owner_id != user.id
        or project is None
    ):
        raise HTTPException(status_code=404, detail="Session not found")
    root = _session_artifact_root(project.root_path, session.worktree_path)
    if root is None or not root.is_dir():
        return []

    artifacts: list[dict[str, Any]] = []
    for relative_path in sorted(_session_changed_files(root)):
        path_parts = Path(relative_path).parts
        if any(part.lower() == "records" for part in path_parts):
            continue
        path = _session_artifact_file(root, relative_path)
        kind = _SESSION_ARTIFACTS.get(Path(relative_path).suffix.lower())
        if path is None or kind is None:
            continue
        stat = path.stat()
        artifacts.append(
            {
                "path": Path(relative_path).as_posix(),
                "name": path.name,
                "kind": kind[0],
                "size": stat.st_size,
                "updated_at": datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(),
            }
        )
        if len(artifacts) == 100:
            break
    return artifacts


@router.get("/api/v1/projects/{project_id}/sessions/{session_id}/tree")
def list_session_files(
    project_id: str,
    session_id: str,
    path: str = Query(default=".", max_length=4096),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    require_member(project_id, db, user)
    session = db.get(AgentSession, session_id)
    project = db.get(ProjectRow, project_id)
    if (
        session is None
        or session.project_id != project_id
        or session.owner_id != user.id
        or project is None
    ):
        raise HTTPException(status_code=404, detail="Session not found")
    root = _session_artifact_root(project.root_path, session.worktree_path)
    directory = _session_tree_directory(root, path) if root else None
    if directory is None:
        raise HTTPException(status_code=404, detail="Directory not found")
    entries = []
    for child in sorted(
        directory.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower())
    ):
        if (
            child.name.startswith(".")
            or child.name in {"node_modules", "__pycache__"}
            or child.is_symlink()
            or not (child.is_dir() or child.is_file())
        ):
            continue
        entries.append(
            {
                "name": child.name,
                "path": child.relative_to(root).as_posix(),
                "is_dir": child.is_dir(),
            }
        )
        if len(entries) == 200:
            break
    return entries


@router.get("/api/v1/projects/{project_id}/sessions/{session_id}/file")
def get_session_file(
    project_id: str,
    session_id: str,
    path: str = Query(min_length=1, max_length=4096),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    require_member(project_id, db, user)
    session = db.get(AgentSession, session_id)
    project = db.get(ProjectRow, project_id)
    if (
        session is None
        or session.project_id != project_id
        or session.owner_id != user.id
        or project is None
    ):
        raise HTTPException(status_code=404, detail="Session not found")
    root = _session_artifact_root(project.root_path, session.worktree_path)
    relative_parts = Path(path).parts
    if (
        root is None
        or path not in _session_changed_files(root)
        or any(part.lower() == "records" for part in relative_parts)
    ):
        raise HTTPException(status_code=404, detail="Artifact not found")
    file = _session_artifact_file(root, path)
    if file is None:
        raise HTTPException(status_code=404, detail="File not found")
    if file.stat().st_size > 512 * 1024:
        raise HTTPException(status_code=413, detail="File is too large to preview")
    try:
        content = file.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=415, detail="File is not UTF-8 text") from exc
    return Response(
        content,
        media_type="text/plain; charset=utf-8",
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.get("/api/v1/projects/{project_id}/sessions/{session_id}/artifact")
def get_session_artifact(
    project_id: str,
    session_id: str,
    path: str = Query(min_length=1, max_length=4096),
    download: bool = False,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    require_member(project_id, db, user)
    session = db.get(AgentSession, session_id)
    project = db.get(ProjectRow, project_id)
    if (
        session is None
        or session.project_id != project_id
        or session.owner_id != user.id
        or project is None
    ):
        raise HTTPException(status_code=404, detail="Session not found")
    root = _session_artifact_root(project.root_path, session.worktree_path)
    path_parts = Path(path).parts
    file = (
        _session_artifact_file(root, path)
        if root
        and path in _session_changed_files(root)
        and not any(part.lower() == "records" for part in path_parts)
        else None
    )
    artifact = _SESSION_ARTIFACTS.get(Path(path).suffix.lower())
    if file is None or artifact is None or file.is_symlink():
        raise HTTPException(status_code=404, detail="Artifact not found")
    size_limit = 5 * 1024 * 1024 if artifact[0] == "image" else 512 * 1024
    if file.stat().st_size > size_limit:
        raise HTTPException(status_code=413, detail="Artifact is too large to preview")
    if artifact[0] == "table" and not download:
        delimiter = "\t" if file.suffix.lower() == ".tsv" else ","
        try:
            with file.open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.reader(stream, delimiter=delimiter))
        except (UnicodeDecodeError, csv.Error) as exc:
            raise HTTPException(
                status_code=422, detail="Could not read table artifact"
            ) from exc
        return JSONResponse(
            {"rows": rows[:100], "truncated": len(rows) > 100},
            headers={"X-Content-Type-Options": "nosniff"},
        )
    return Response(
        content=file.read_bytes(),
        media_type=artifact[1],
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.post(
    "/api/v1/projects/{project_id}/sessions/{session_id}/config-option",
    status_code=202,
)
def set_session_config_option(
    project_id: str,
    session_id: str,
    body: SessionConfigOption,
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
        "config_option",
        {"config_id": body.config_id, "value": body.value},
    )
    db.commit()
    return {"status": "queued"}


@router.post("/api/v1/projects/{project_id}/sessions", status_code=202)
def create_agent_session(
    project_id: str,
    body: SessionCreate,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    require_member(project_id, db, user, _EDITOR_ROLES)
    project = db.get(ProjectRow, project_id)
    from ..agents.registry import AgentRegistry

    if project is None or AgentRegistry().resolve(body.agent) is None:
        raise HTTPException(status_code=409, detail="ACP agent is unavailable")
    if body.agent != "opencode" and not json.loads(
        project.agent_settings_json or "{}"
    ).get(body.agent, False):
        raise HTTPException(status_code=409, detail="ACP agent is disabled")
    session = AgentSession(
        id=str(uuid4()),
        project_id=project_id,
        owner_id=user.id,
        agent=body.agent,
        status="queued",
    )
    db.add(session)
    _event(db, project_id, "session.queued", {"session_id": session.id})
    db.commit()
    request.app.state.agent_manager.submit(session.id)
    return {"id": session.id, "status": session.status}


@router.get("/api/v1/projects/{project_id}/sessions/{session_id}/events")
def list_session_events(
    project_id: str,
    session_id: str,
    after: int = Query(default=0, ge=0),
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


@router.get("/api/v1/projects/{project_id}/sessions/{session_id}/events/stream")
def stream_session_events(
    project_id: str,
    session_id: str,
    request: Request,
    after: int = Query(default=0, ge=0),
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
    db.rollback()

    def read_after(cursor: int) -> list[tuple[int, dict[str, Any]]]:
        with request.app.state.sessions() as stream_db:
            rows = stream_db.scalars(
                select(SessionEvent)
                .where(
                    SessionEvent.session_id == session_id,
                    SessionEvent.id > cursor,
                )
                .order_by(SessionEvent.id)
                .limit(100)
            )
            return [
                (
                    row.id,
                    {
                        "source": row.source,
                        "kind": row.kind,
                        "payload": json.loads(row.payload_json),
                        "created_at": row.created_at.isoformat(),
                    },
                )
                for row in rows
            ]

    return _event_stream(request, after, read_after)


@router.post(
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
        delivery_id=body.client_id,
    )
    db.commit()
    return {"status": "queued"}


@router.post(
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


@router.post(
    "/api/v1/projects/{project_id}/sessions/{session_id}/prompt/cancel",
    status_code=202,
)
def cancel_prompt(
    project_id: str,
    session_id: str,
    body: PromptCancellation,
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
    if session.status not in {"starting", "active"}:
        raise HTTPException(status_code=409, detail="Session is not active")
    prompts = db.scalars(
        select(SessionEvent.payload_json).where(
            SessionEvent.session_id == session_id,
            SessionEvent.source == "user",
            SessionEvent.kind == "prompt",
        )
    )
    if not any(
        json.loads(payload).get("client_id") == body.client_id for payload in prompts
    ):
        raise HTTPException(status_code=404, detail="Prompt not found")
    _session_event(
        db,
        session_id,
        "user",
        "cancel_prompt",
        {"client_id": body.client_id},
    )
    db.commit()
    return {"status": "cancel_requested"}


@router.post(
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


@router.post(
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
        raise HTTPException(status_code=422, detail="Decision must be allow or deny")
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
        raise HTTPException(status_code=409, detail="Permission was already decided")
    _session_event(
        db,
        session_id,
        "user",
        "permission_response",
        {"permission_id": permission_id, "decision": body.decision},
    )
    db.commit()
    return {"status": "submitted"}


@router.post(
    "/api/v1/projects/{project_id}/sessions/{session_id}/elicitation/{elicitation_id}",
    status_code=202,
)
def answer_elicitation(
    project_id: str,
    session_id: str,
    elicitation_id: str,
    body: ElicitationDecision,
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
    if body.action not in {"accept", "decline"}:
        raise HTTPException(status_code=422, detail="Action must be accept or decline")
    _lock_session_events(db, session_id)
    requests = db.scalars(
        select(SessionEvent.payload_json).where(
            SessionEvent.session_id == session_id,
            SessionEvent.source == "agent",
            SessionEvent.kind == "elicitation_request",
        )
    )
    if not any(
        (payload := json.loads(raw)).get("elicitation_id") == elicitation_id
        and payload.get("request_id") == body.request_id
        for raw in requests
    ):
        raise HTTPException(status_code=404, detail="Elicitation request not found")
    responses = db.scalars(
        select(SessionEvent.payload_json).where(
            SessionEvent.session_id == session_id,
            SessionEvent.source == "user",
            SessionEvent.kind == "elicitation_response",
        )
    )
    if any(
        json.loads(raw).get("elicitation_id") == elicitation_id for raw in responses
    ):
        raise HTTPException(status_code=409, detail="Elicitation was already answered")
    _session_event(
        db,
        session_id,
        "user",
        "elicitation_response",
        {
            "elicitation_id": elicitation_id,
            "request_id": body.request_id,
            "action": body.action,
            "content": body.content,
        },
    )
    db.commit()
    return {"status": "submitted"}
