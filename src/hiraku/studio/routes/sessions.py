"""Session creation, prompts, cancellation and permissions"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import csv
import difflib
import os
import shutil
import subprocess
import sys
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from ag_ui.core import (
    RunAgentInput,
    RunStartedEvent,
)
from ag_ui.encoder import EventEncoder
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from hiraku.studio.ag_ui import project_events

from ...persistence.database import (
    AgentSession,
    JobRow,
    Message,
    ProjectRow,
    SessionCommand,
    SessionEvent,
)
from ...persistence.events import add_project_event as _event
from ...persistence.events import add_session_event as _session_event
from ...persistence.events import lock_session_events as _lock_session_events
from ..dependencies import get_db, require_project
from ..responses import (
    ChangedPathResponse,
    OperationResponse,
    SessionArtifactResponse,
    SessionDiffResponse,
    SessionResponse,
    SessionTreeEntryResponse,
    TableArtifactResponse,
)
from ..responses import session_response as _session_response
from ..schemas import (
    ElicitationDecision,
    PermissionDecision,
    PromptCancellation,
    SessionConfigOption,
    SessionCreate,
    SessionPrompt,
    SessionTitleUpdate,
)

router = APIRouter(tags=["sessions"])


def _remove_empty_draft_worktree(
    root: Path, worktree_path: str, session_id: str
) -> bool:
    """Remove only a clean worktree at the path owned by a draft session."""
    root = root.resolve()
    worktree = Path(worktree_path).resolve()
    expected = (root / ".hiraku" / "studio" / "worktrees" / session_id).resolve()
    if worktree != expected or not worktree.is_dir():
        return False

    status = subprocess.run(
        [
            "git",
            "-C",
            str(worktree),
            "status",
            "--porcelain",
            "--untracked-files=all",
            "--ignored=matching",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if status.returncode != 0 or status.stdout.strip():
        return False

    removed = subprocess.run(
        ["git", "-C", str(root), "worktree", "remove", str(worktree)],
        check=False,
        capture_output=True,
        text=True,
    )
    return removed.returncode == 0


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


def _launch_desktop_app(arguments: list[str]) -> None:
    options = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if os.name == "nt":
        subprocess.Popen(arguments, **options)
    else:
        subprocess.Popen(arguments, start_new_session=True, **options)


def _launch_file_manager(path: Path) -> None:
    if sys.platform == "darwin":
        _launch_desktop_app(["open", "-R", str(path)])
        return
    if os.name == "nt":
        _launch_desktop_app(["explorer.exe", "/select,", str(path)])
        return

    manager = ""
    if shutil.which("xdg-mime"):
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            manager = (
                subprocess.run(
                    ["xdg-mime", "query", "default", "inode/directory"],
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=2,
                )
                .stdout.strip()
                .lower()
            )
    for app, executable in (
        ("nautilus", "nautilus"),
        ("dolphin", "dolphin"),
        ("caja", "caja"),
    ):
        if app in manager and shutil.which(executable):
            _launch_desktop_app([executable, "--select", str(path)])
            return
    opener = shutil.which("xdg-open")
    if opener:
        _launch_desktop_app([opener, str(path.parent)])
        return
    raise OSError("No file manager launcher is available")


def _launch_text_editor(path: Path) -> None:
    if sys.platform == "darwin":
        _launch_desktop_app(["open", "-t", str(path)])
        return
    if os.name == "nt":
        os.startfile(path)  # type: ignore[attr-defined]
        return

    desktop_id = ""
    if shutil.which("xdg-mime"):
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            desktop_id = subprocess.run(
                ["xdg-mime", "query", "default", "text/plain"],
                check=False,
                capture_output=True,
                text=True,
                timeout=2,
            ).stdout.strip()
    if desktop_id and shutil.which("gio"):
        data_home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
        data_dirs = os.environ.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share")
        entries = [data_home, *(Path(item) for item in data_dirs.split(":") if item)]
        desktop_file = next(
            (
                base / "applications" / desktop_id
                for base in entries
                if (base / "applications" / desktop_id).is_file()
            ),
            None,
        )
        if desktop_file:
            _launch_desktop_app(["gio", "launch", str(desktop_file), path.as_uri()])
            return
    opener = shutil.which("xdg-open")
    if opener:
        _launch_desktop_app([opener, str(path)])
        return
    raise OSError("No text editor launcher is available")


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


@router.get(
    "/api/v1/projects/{project_id}/sessions/{session_id}/diff",
    response_model=SessionDiffResponse | list[ChangedPathResponse],
)
def get_session_diff(
    project_id: str,
    session_id: str,
    path: str | None = Query(default=None, max_length=4096),
    db: Session = Depends(get_db),
) -> dict[str, Any] | list[dict[str, str]]:
    require_project(project_id, db)
    session = db.get(AgentSession, session_id)
    project = db.get(ProjectRow, project_id)
    if session is None or session.project_id != project_id or project is None:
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


@router.get(
    "/api/v1/projects/{project_id}/sessions", response_model=list[SessionResponse]
)
def list_agent_sessions(
    project_id: str,
    db: Session = Depends(get_db),
) -> list[SessionResponse]:
    require_project(project_id, db)
    rows = list(
        db.scalars(
            select(AgentSession)
            .where(AgentSession.project_id == project_id)
            .order_by(AgentSession.created_at.desc())
        )
    )
    generating = _generating_sessions(db, [row.id for row in rows])
    cursors, active_prompts = _session_stream_state(db, [row.id for row in rows])
    return [
        _session_response(
            row,
            is_generating=row.id in generating,
            event_cursor=cursors.get(row.id, 0),
            active_prompt_ids=active_prompts.get(row.id, []),
        )
        for row in rows
    ]


def _generating_sessions(db: Session, session_ids: list[str]) -> set[str]:
    if not session_ids:
        return set()
    return set(
        db.scalars(
            select(SessionCommand.session_id).where(
                SessionCommand.session_id.in_(session_ids),
                SessionCommand.kind == "prompt",
                SessionCommand.status.in_(("pending", "running")),
            )
        )
    )


def _session_stream_state(
    db: Session, session_ids: list[str]
) -> tuple[dict[str, int], dict[str, list[str]]]:
    if not session_ids:
        return {}, {}
    cursors = dict(
        db.execute(
            select(SessionEvent.session_id, func.max(SessionEvent.id))
            .where(SessionEvent.session_id.in_(session_ids))
            .group_by(SessionEvent.session_id)
        ).all()
    )
    active_prompts: dict[str, list[str]] = {}
    for session_id, client_id in db.execute(
        select(SessionCommand.session_id, SessionCommand.delivery_id).where(
            SessionCommand.session_id.in_(session_ids),
            SessionCommand.kind == "prompt",
            SessionCommand.status.in_(("pending", "running")),
        )
    ):
        active_prompts.setdefault(session_id, []).append(client_id)
    return cursors, active_prompts


@router.get(
    "/api/v1/projects/{project_id}/sessions/{session_id}",
    response_model=SessionResponse,
)
def get_agent_session(
    project_id: str,
    session_id: str,
    db: Session = Depends(get_db),
) -> SessionResponse:
    require_project(project_id, db)
    session = db.get(AgentSession, session_id)
    if session is None or session.project_id != project_id:
        raise HTTPException(status_code=404, detail="Session not found")
    cursors, active_prompts = _session_stream_state(db, [session.id])
    return _session_response(
        session,
        is_generating=session.id in _generating_sessions(db, [session.id]),
        event_cursor=cursors.get(session.id, 0),
        active_prompt_ids=active_prompts.get(session.id, []),
    )


@router.patch(
    "/api/v1/projects/{project_id}/sessions/{session_id}",
    response_model=SessionResponse,
)
def rename_agent_session(
    project_id: str,
    session_id: str,
    body: SessionTitleUpdate,
    db: Session = Depends(get_db),
) -> SessionResponse:
    require_project(project_id, db)
    session = db.get(AgentSession, session_id)
    if session is None or session.project_id != project_id:
        raise HTTPException(status_code=404, detail="Session not found")
    session.title = body.title.strip()
    db.commit()
    return _session_response(
        session, is_generating=session.id in _generating_sessions(db, [session.id])
    )


@router.delete(
    "/api/v1/projects/{project_id}/sessions/{session_id}",
    status_code=204,
    responses={202: {"model": OperationResponse}},
)
def delete_agent_session(
    project_id: str,
    session_id: str,
    db: Session = Depends(get_db),
) -> Response:
    project = require_project(project_id, db)
    session = db.get(AgentSession, session_id)
    if session is None or session.project_id != project_id:
        raise HTTPException(status_code=404, detail="Session not found")

    project_sessions = list(
        db.scalars(select(AgentSession).where(AgentSession.project_id == project_id))
    )
    children: dict[str, list[AgentSession]] = {}
    for item in project_sessions:
        if item.parent_session_id:
            children.setdefault(item.parent_session_id, []).append(item)
    sessions_to_delete = []
    pending = [session]
    seen = set()
    while pending:
        item = pending.pop()
        if item.id in seen:
            continue
        seen.add(item.id)
        sessions_to_delete.append(item)
        pending.extend(children.get(item.id, []))

    still_stopping = False
    for item in sessions_to_delete:
        if item.status in {"queued", "starting", "active", "running"}:
            _lock_session_events(db, item.id)
            db.refresh(item)
        if item.status == "queued":
            cancelled = db.execute(
                update(AgentSession)
                .where(AgentSession.id == item.id, AgentSession.status == "queued")
                .values(status="cancelled", updated_at=datetime.now(UTC))
            ).rowcount
            if cancelled:
                item.status = "cancelled"
                _event(
                    db,
                    project_id,
                    "session.updated",
                    {"session_id": item.id, "status": "cancelled"},
                )
            else:
                db.refresh(item)
        if item.status in {"starting", "active", "running"}:
            _session_event(db, item.id, "user", "cancel", {})
            item.status = "cancel_requested"
        if item.status == "cancel_requested":
            still_stopping = True

    if still_stopping:
        db.commit()
        return JSONResponse(status_code=202, content={"status": "stopping"})

    empty_worktrees = [
        (Path(project.root_path), item.worktree_path, item.id)
        for item in sessions_to_delete
        if not item.objective and item.worktree_path
    ]
    session_ids = [item.id for item in sessions_to_delete]
    db.execute(delete(SessionEvent).where(SessionEvent.session_id.in_(session_ids)))
    db.execute(delete(Message).where(Message.session_id.in_(session_ids)))
    db.execute(
        update(JobRow).where(JobRow.session_id.in_(session_ids)).values(session_id=None)
    )
    db.execute(delete(AgentSession).where(AgentSession.id.in_(session_ids)))
    db.commit()
    for root, worktree_path, session_id in empty_worktrees:
        _remove_empty_draft_worktree(root, worktree_path, session_id)
    return Response(status_code=204)


@router.post(
    "/api/v1/projects/{project_id}/sessions/{session_id}/retry",
    status_code=202,
    response_model=OperationResponse,
    response_model_exclude_none=True,
)
def retry_agent_session(
    project_id: str,
    session_id: str,
    request: Request,
    db: Session = Depends(get_db),
) -> OperationResponse:
    require_project(project_id, db)
    previous = db.get(AgentSession, session_id)
    if previous is None or previous.project_id != project_id:
        raise HTTPException(status_code=404, detail="Session not found")
    if previous.status != "interrupted":
        raise HTTPException(status_code=409, detail="Session is not interrupted")
    previous_prompt = db.scalar(
        select(SessionEvent)
        .where(
            SessionEvent.session_id == previous.id,
            SessionEvent.source == "user",
            SessionEvent.kind == "prompt",
        )
        .order_by(SessionEvent.id.desc())
    )
    if previous_prompt is None:
        raise HTTPException(status_code=409, detail="No prompt is available to retry")
    messages = list(
        db.scalars(
            select(Message)
            .where(Message.session_id == previous.id)
            .order_by(Message.created_at, Message.id)
        )
    )
    session_id_new = str(uuid4())
    retry_id = str(uuid4())
    source_prompt_id = previous_prompt.payload.get("message_id")
    retry_source = db.get(Message, source_prompt_id) if source_prompt_id else None
    if retry_source is None:
        retry_source = next(
            (
                message
                for message in reversed(messages)
                if message.role == "user"
                and message.content == previous_prompt.payload.get("text")
            ),
            None,
        )
    retry_message_id = retry_id
    replacement = AgentSession(
        id=session_id_new,
        project_id=project_id,
        parent_session_id=previous.parent_session_id,
        title=previous.title,
        objective=previous.objective,
        agent=previous.agent,
        status="queued",
    )
    db.add(replacement)
    for message in messages:
        db.add(
            Message(
                id=retry_message_id if message is retry_source else str(uuid4()),
                session_id=session_id_new,
                role=message.role,
                content=message.content,
                delivery_id=retry_id if message is retry_source else None,
            )
        )
    payload = previous_prompt.payload
    _session_event(
        db,
        session_id_new,
        "user",
        "prompt",
        {
            "text": payload.get("text", ""),
            "attachments": payload.get("attachments", []),
            "client_id": retry_id,
            "message_id": retry_message_id,
        },
        delivery_id=retry_id,
    )
    if retry_source is None:
        db.add(
            Message(
                id=retry_message_id,
                session_id=session_id_new,
                role="user",
                content=payload.get("text", ""),
                delivery_id=retry_id,
            )
        )
    _event(db, project_id, "session.queued", {"session_id": session_id_new})
    db.commit()
    request.app.state.agent_manager.submit(session_id_new)
    return {"id": session_id_new, "session_id": session_id_new, "status": "queued"}


@router.get(
    "/api/v1/projects/{project_id}/sessions/{session_id}/messages",
    response_model=list[dict[str, Any]],
)
def list_session_messages(
    project_id: str,
    session_id: str,
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    require_project(project_id, db)
    session = db.get(AgentSession, session_id)
    if session is None or session.project_id != project_id:
        raise HTTPException(status_code=404, detail="Session not found")
    rows = db.scalars(
        select(Message)
        .where(Message.session_id == session_id)
        .order_by(Message.created_at, Message.id)
    )
    from ..responses import message_response

    return [message_response(row) for row in rows]


@router.get(
    "/api/v1/projects/{project_id}/sessions/{session_id}/artifacts",
    response_model=list[SessionArtifactResponse],
)
def list_session_artifacts(
    project_id: str,
    session_id: str,
    db: Session = Depends(get_db),
) -> list[SessionArtifactResponse]:
    require_project(project_id, db)
    session = db.get(AgentSession, session_id)
    project = db.get(ProjectRow, project_id)
    if session is None or session.project_id != project_id or project is None:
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


@router.get(
    "/api/v1/projects/{project_id}/sessions/{session_id}/tree",
    response_model=list[SessionTreeEntryResponse],
)
def list_session_files(
    project_id: str,
    session_id: str,
    path: str = Query(default=".", max_length=4096),
    db: Session = Depends(get_db),
) -> list[SessionTreeEntryResponse]:
    require_project(project_id, db)
    session = db.get(AgentSession, session_id)
    project = db.get(ProjectRow, project_id)
    if session is None or session.project_id != project_id or project is None:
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
    db: Session = Depends(get_db),
) -> Response:
    require_project(project_id, db)
    session = db.get(AgentSession, session_id)
    project = db.get(ProjectRow, project_id)
    if session is None or session.project_id != project_id or project is None:
        raise HTTPException(status_code=404, detail="Session not found")
    root = _session_artifact_root(project.root_path, session.worktree_path)
    relative_parts = Path(path).parts
    if root is None or any(part.lower() == "records" for part in relative_parts):
        raise HTTPException(status_code=404, detail="File not found")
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


def _session_file_for_desktop_action(
    project_id: str,
    session_id: str,
    path: str,
    db: Session,
) -> Path:
    require_project(project_id, db)
    session = db.get(AgentSession, session_id)
    project = db.get(ProjectRow, project_id)
    if session is None or session.project_id != project_id or project is None:
        raise HTTPException(status_code=404, detail="Session not found")
    root = _session_artifact_root(project.root_path, session.worktree_path)
    if root is None or any(part.lower() == "records" for part in Path(path).parts):
        raise HTTPException(status_code=404, detail="File not found")
    file = _session_artifact_file(root, path)
    if file is None:
        raise HTTPException(status_code=404, detail="File not found")
    return file


@router.post("/api/v1/projects/{project_id}/sessions/{session_id}/open-in-editor")
def open_session_file_in_editor(
    project_id: str,
    session_id: str,
    path: str = Query(min_length=1, max_length=4096),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    file = _session_file_for_desktop_action(project_id, session_id, path, db)
    try:
        _launch_text_editor(file)
    except OSError as exc:
        raise HTTPException(
            status_code=503, detail="Could not open the text editor"
        ) from exc
    return {"status": "opened"}


@router.post("/api/v1/projects/{project_id}/sessions/{session_id}/reveal-in-files")
def reveal_session_file_in_files(
    project_id: str,
    session_id: str,
    path: str = Query(min_length=1, max_length=4096),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    file = _session_file_for_desktop_action(project_id, session_id, path, db)
    try:
        _launch_file_manager(file)
    except OSError as exc:
        raise HTTPException(
            status_code=503, detail="Could not open the file manager"
        ) from exc
    return {"status": "opened"}


@router.get(
    "/api/v1/projects/{project_id}/sessions/{session_id}/artifact",
    responses={200: {"model": TableArtifactResponse}},
)
def get_session_artifact(
    project_id: str,
    session_id: str,
    path: str = Query(min_length=1, max_length=4096),
    download: bool = False,
    db: Session = Depends(get_db),
) -> Response:
    require_project(project_id, db)
    session = db.get(AgentSession, session_id)
    project = db.get(ProjectRow, project_id)
    if session is None or session.project_id != project_id or project is None:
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
    response_model=OperationResponse,
    response_model_exclude_none=True,
)
def set_session_config_option(
    project_id: str,
    session_id: str,
    body: SessionConfigOption,
    db: Session = Depends(get_db),
) -> OperationResponse:
    require_project(project_id, db)
    session = db.get(AgentSession, session_id)
    if session is None or session.project_id != project_id:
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


@router.post(
    "/api/v1/projects/{project_id}/sessions",
    status_code=202,
    response_model=OperationResponse,
    response_model_exclude_none=True,
)
def create_agent_session(
    project_id: str,
    body: SessionCreate,
    request: Request,
    db: Session = Depends(get_db),
) -> OperationResponse:
    require_project(project_id, db)
    project = db.get(ProjectRow, project_id)
    registry = request.app.state.agent_registry
    if project is None or registry.resolve(body.agent) is None:
        raise HTTPException(status_code=409, detail="ACP agent is unavailable")
    if not project.agent_settings.get(
        body.agent, registry.enabled_by_default(body.agent)
    ):
        raise HTTPException(status_code=409, detail="ACP agent is disabled")
    session = AgentSession(
        id=str(uuid4()),
        project_id=project_id,
        title=body.title.strip(),
        agent=body.agent,
        status="queued",
    )
    db.add(session)
    _event(db, project_id, "session.queued", {"session_id": session.id})
    db.commit()
    request.app.state.agent_manager.submit(session.id)
    return {"id": session.id, "status": session.status}


@router.post(
    "/api/v1/projects/{project_id}/sessions/{session_id}/prompt",
    status_code=202,
    response_model=OperationResponse,
    response_model_exclude_none=True,
)
def prompt_session(
    project_id: str,
    session_id: str,
    body: SessionPrompt,
    request: Request,
    db: Session = Depends(get_db),
) -> OperationResponse:
    require_project(project_id, db)
    session = db.get(AgentSession, session_id)
    if session is None or session.project_id != project_id:
        raise HTTPException(status_code=404, detail="Session not found")
    _lock_session_events(db, session_id)
    db.refresh(session)
    if session.status not in {"queued", "starting", "active"}:
        raise HTTPException(status_code=409, detail="Session is not active")
    client_id = body.client_id or str(uuid4())
    message_id = str(uuid4())
    event = _session_event(
        db,
        session_id,
        "user",
        "prompt",
        {
            "text": body.text,
            "client_id": client_id,
            "message_id": message_id,
            "attachments": [
                attachment.model_dump(exclude_none=True)
                for attachment in body.attachments
            ],
        },
        delivery_id=client_id,
    )
    message_id = event.payload.get("message_id", message_id)
    if (
        db.scalar(
            select(Message).where(
                Message.session_id == session_id,
                Message.delivery_id == client_id,
            )
        )
        is None
    ):
        db.add(
            Message(
                id=message_id,
                session_id=session_id,
                role="user",
                content=body.text,
                delivery_id=client_id,
            )
        )
    if not session.objective:
        session.objective = body.text.strip() or f"Review {body.attachments[0].name}"
        session.title = " ".join(session.objective.split())[:80] or "New Chat"
    db.commit()
    if session.status == "queued":
        request.app.state.agent_manager.submit(session_id)
    return {"id": message_id, "status": "queued"}


@router.post(
    "/api/v1/projects/{project_id}/sessions/{session_id}/cancel",
    status_code=202,
    response_model=OperationResponse,
    response_model_exclude_none=True,
)
async def cancel_session(
    project_id: str,
    session_id: str,
    request: Request,
    db: Session = Depends(get_db),
) -> OperationResponse:
    require_project(project_id, db)
    session = db.get(AgentSession, session_id)
    if session is None or session.project_id != project_id:
        raise HTTPException(status_code=404, detail="Session not found")
    try:
        status = await request.app.state.agent_sessions.cancel(session_id)
    except ValueError as exc:
        if str(exc) == "Session not found":
            raise HTTPException(status_code=404, detail="Session not found") from exc
        raise HTTPException(status_code=409, detail="Session is not active") from exc
    return {"status": status}


@router.post(
    "/api/v1/projects/{project_id}/sessions/{session_id}/prompt/cancel",
    status_code=202,
    response_model=OperationResponse,
    response_model_exclude_none=True,
)
def cancel_prompt(
    project_id: str,
    session_id: str,
    body: PromptCancellation,
    db: Session = Depends(get_db),
) -> OperationResponse:
    require_project(project_id, db)
    session = db.get(AgentSession, session_id)
    if session is None or session.project_id != project_id:
        raise HTTPException(status_code=404, detail="Session not found")
    if session.status not in {"starting", "active"}:
        raise HTTPException(status_code=409, detail="Session is not active")
    prompts = db.scalars(
        select(SessionEvent.payload).where(
            SessionEvent.session_id == session_id,
            SessionEvent.source == "user",
            SessionEvent.kind == "prompt",
        )
    )
    if not any(payload.get("client_id") == body.client_id for payload in prompts):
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
    response_model=OperationResponse,
    response_model_exclude_none=True,
)
def cancel_native_subagent(
    project_id: str,
    session_id: str,
    native_session_id: str,
    db: Session = Depends(get_db),
) -> OperationResponse:
    require_project(project_id, db)
    session = db.get(AgentSession, session_id)
    if (
        session is None
        or session.project_id != project_id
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
        payload = event.payload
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
    response_model=OperationResponse,
    response_model_exclude_none=True,
)
def decide_permission(
    project_id: str,
    session_id: str,
    permission_id: str,
    body: PermissionDecision,
    db: Session = Depends(get_db),
) -> OperationResponse:
    require_project(project_id, db)
    session = db.get(AgentSession, session_id)
    if session is None or session.project_id != project_id:
        raise HTTPException(status_code=404, detail="Session not found")
    if session.status not in {"starting", "active"}:
        raise HTTPException(status_code=409, detail="Session is not active")
    _lock_session_events(db, session_id)
    permission_events = db.scalars(
        select(SessionEvent.payload).where(
            SessionEvent.session_id == session_id,
            SessionEvent.source == "agent",
            SessionEvent.kind == "permission_request",
        )
    )
    request_payload = next(
        (
            payload
            for payload in permission_events
            if payload.get("permission_id") == permission_id
        ),
        None,
    )
    if request_payload is None:
        raise HTTPException(status_code=404, detail="Permission request not found")
    options = request_payload.get("options")
    offered_ids = {
        option.get("optionId")
        for option in options or []
        if isinstance(option, dict) and isinstance(option.get("optionId"), str)
    }
    if not body.cancel and body.option_id not in offered_ids:
        raise HTTPException(status_code=422, detail="Option was not offered")
    decision_events = db.scalars(
        select(SessionEvent.payload).where(
            SessionEvent.session_id == session_id,
            SessionEvent.source == "user",
            SessionEvent.kind == "permission_response",
        )
    )
    if any(
        payload.get("permission_id") == permission_id for payload in decision_events
    ):
        raise HTTPException(status_code=409, detail="Permission was already decided")
    _session_event(
        db,
        session_id,
        "user",
        "permission_response",
        {
            "permission_id": permission_id,
            "option_id": body.option_id,
            "cancel": body.cancel,
        },
    )
    db.commit()
    return {"status": "submitted"}


@router.post(
    "/api/v1/projects/{project_id}/sessions/{session_id}/elicitation/{elicitation_id}",
    status_code=202,
    response_model=OperationResponse,
    response_model_exclude_none=True,
)
def answer_elicitation(
    project_id: str,
    session_id: str,
    elicitation_id: str,
    body: ElicitationDecision,
    db: Session = Depends(get_db),
) -> OperationResponse:
    require_project(project_id, db)
    session = db.get(AgentSession, session_id)
    if session is None or session.project_id != project_id:
        raise HTTPException(status_code=404, detail="Session not found")
    if session.status not in {"starting", "active"}:
        raise HTTPException(status_code=409, detail="Session is not active")
    _lock_session_events(db, session_id)
    requests = db.scalars(
        select(SessionEvent.payload).where(
            SessionEvent.session_id == session_id,
            SessionEvent.source == "agent",
            SessionEvent.kind == "elicitation_request",
        )
    )
    if not any(
        (payload := raw).get("elicitation_id") == elicitation_id
        and payload.get("request_id") == body.request_id
        for raw in requests
    ):
        raise HTTPException(status_code=404, detail="Elicitation request not found")
    responses = db.scalars(
        select(SessionEvent.payload).where(
            SessionEvent.session_id == session_id,
            SessionEvent.source == "user",
            SessionEvent.kind == "elicitation_response",
        )
    )
    if any(raw.get("elicitation_id") == elicitation_id for raw in responses):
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


async def iter_session_events(
    request: Request,
    session_id: str,
    after: int = 0,
) -> AsyncIterator[dict[str, Any]]:
    cursor = after
    poll_interval = getattr(
        request.app.state,
        "session_event_poll_interval",
        0.075,
    )
    last_heartbeat = time.monotonic()

    def read_after(cursor: int) -> list[dict[str, Any]]:
        with request.app.state.sessions() as db:
            rows = db.scalars(
                select(SessionEvent)
                .where(
                    SessionEvent.session_id == session_id,
                    SessionEvent.id > cursor,
                )
                .order_by(SessionEvent.id)
                .limit(100)
            )

            return [
                {
                    "id": row.id,
                    "source": row.source,
                    "kind": row.kind,
                    "payload": row.payload,
                    "created_at": row.created_at.isoformat(),
                }
                for row in rows
            ]

    while not await request.is_disconnected():
        events = await asyncio.to_thread(read_after, cursor)

        if not events:
            await asyncio.sleep(poll_interval)
            if time.monotonic() - last_heartbeat >= 15:
                last_heartbeat = time.monotonic()
                yield {"_heartbeat": True}
            continue

        for event in events:
            cursor = event["id"]
            yield event


def _session_active_prompt(db: Session, session_id: str) -> SessionCommand | None:
    commands = list(
        db.scalars(
            select(SessionCommand)
            .where(
                SessionCommand.session_id == session_id,
                SessionCommand.kind == "prompt",
                SessionCommand.status.in_(("pending", "running")),
            )
            .order_by(SessionCommand.id)
        )
    )
    running = next(
        (command for command in commands if command.status == "running"), None
    )
    return running or next(iter(commands), None)


@router.get("/api/v1/projects/{project_id}/sessions/{session_id}/agui/thread")
def get_agui_session_thread(
    project_id: str,
    session_id: str,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return the server-owned AG-UI transcript and active durable run."""
    require_project(project_id, db)
    session = db.get(AgentSession, session_id)
    if session is None or session.project_id != project_id:
        raise HTTPException(status_code=404, detail="Session not found")
    active_prompt = _session_active_prompt(db, session_id)
    prompt_events = db.scalars(
        select(SessionEvent).where(
            SessionEvent.session_id == session_id,
            SessionEvent.source == "user",
            SessionEvent.kind == "prompt",
        )
    )
    attachments_by_message_id = {
        event.payload.get("message_id"): event.payload.get("attachments", [])
        for event in prompt_events
        if event.payload.get("message_id")
    }
    rows = db.scalars(
        select(Message)
        .where(Message.session_id == session_id)
        .order_by(Message.created_at, Message.id)
    )
    messages = []
    for row in rows:
        if (
            active_prompt
            and row.role == "assistant"
            and row.delivery_id == f"assistant:{active_prompt.delivery_id}"
        ):
            continue
        message: dict[str, Any] = {
            "id": row.id,
            "role": row.role,
            "content": row.content,
        }
        if row.role == "user" and attachments_by_message_id.get(row.id):
            parts: list[dict[str, Any]] = []
            if row.content:
                parts.append({"type": "text", "text": row.content})
            for attachment in attachments_by_message_id[row.id]:
                name = str(attachment.get("name") or "attachment")
                for part in attachment.get("content", []):
                    part_type = part.get("type")
                    if part_type == "text":
                        mime_type = "text/plain"
                        data = base64.b64encode(
                            str(part.get("text") or "").encode("utf-8")
                        ).decode("ascii")
                    else:
                        mime_type = str(
                            part.get("mime_type")
                            or attachment.get("content_type")
                            or "application/octet-stream"
                        )
                        data = part.get("data")
                    if not data:
                        continue
                    media_type = (
                        "image" if mime_type.startswith("image/") else "document"
                    )
                    parts.append(
                        {
                            "type": media_type,
                            "source": {
                                "type": "data",
                                "value": data,
                                "mimeType": mime_type,
                            },
                            "metadata": {"filename": name},
                        }
                    )
            message["content"] = parts
        messages.append(message)
    return {
        "id": session_id,
        "messages": messages,
        "running": active_prompt is not None,
        "runId": active_prompt.delivery_id if active_prompt else None,
    }


@router.get(
    "/api/v1/projects/{project_id}/sessions/{session_id}/agui/stream",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
def connect_agui_session(
    project_id: str,
    session_id: str,
    request: Request,
    run_id: str = Query(min_length=1, max_length=100),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    """Rejoin a persisted run by replaying its durable session journal."""
    require_project(project_id, db)
    session = db.get(AgentSession, session_id)
    if session is None or session.project_id != project_id:
        raise HTTPException(status_code=404, detail="Session not found")
    prompt_events = db.scalars(
        select(SessionEvent)
        .where(
            SessionEvent.session_id == session_id,
            SessionEvent.source == "user",
            SessionEvent.kind == "prompt",
        )
        .order_by(SessionEvent.id)
    )
    prompt_event = next(
        (event for event in prompt_events if event.payload.get("client_id") == run_id),
        None,
    )
    if prompt_event is None:
        raise HTTPException(status_code=404, detail="Run not found")
    after = prompt_event.id
    db.rollback()

    async def stream():
        encoder = EventEncoder()
        yield encoder.encode(RunStartedEvent(thread_id=session_id, run_id=run_id))
        async for frame in project_events(
            iter_session_events(request, session_id, after=after),
            session_id,
            run_id,
            include_run_started=False,
        ):
            yield frame

    return StreamingResponse(
        stream(),
        media_type=EventEncoder().get_content_type(),
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post(
    "/api/v1/projects/{project_id}/sessions/{session_id}/agui",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
def agui_session(
    project_id: str,
    session_id: str,
    body: RunAgentInput,
    request: Request,
    db: Session = Depends(get_db),
):
    require_project(project_id, db)
    session = db.get(AgentSession, session_id)
    if session is None or session.project_id != project_id:
        raise HTTPException(status_code=404, detail="Session not found")
    if body.thread_id != session_id:
        raise HTTPException(status_code=400, detail="Invalid thread ID")
    state = body.state if isinstance(body.state, dict) else {}
    operation = (
        state.get("hiraku", {}).get("operation")
        if isinstance(state.get("hiraku"), dict)
        else None
    )
    connect_only = operation in {"connect", "subscribe"}
    after_value = state.get("hiraku", {}).get("after", 0)
    try:
        after = max(0, int(after_value))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid event cursor") from None
    if not connect_only:
        message = next(
            (item for item in reversed(body.messages) if item.role == "user"), None
        )
        if message is None:
            raise HTTPException(status_code=400, detail="Expected a user message")
        text = message.content if isinstance(message.content, str) else ""
        attachments = []
        for part in message.content if isinstance(message.content, list) else []:
            part_data = part.model_dump(mode="json", by_alias=True, exclude_none=True)
            if part_data.get("type") not in {"image", "document"}:
                continue
            source = part_data.get("source", {})
            if source.get("type") != "data":
                raise HTTPException(
                    status_code=422,
                    detail="ACP attachments must be included as inline AG-UI data",
                )
            mime_type = source.get("mimeType", "")
            attachment_type = "image" if part_data["type"] == "image" else "file"
            attachments.append(
                {
                    "id": part_data.get("id") or str(uuid4()),
                    "name": (part_data.get("metadata") or {}).get("name")
                    or "attachment",
                    "type": attachment_type,
                    "content_type": mime_type,
                    "content": [
                        {
                            "type": attachment_type,
                            "data": source["value"],
                            "mime_type": mime_type,
                        }
                    ],
                }
            )
        try:
            prompt_session(
                project_id=project_id,
                session_id=session_id,
                body=SessionPrompt(
                    text=text, client_id=body.run_id, attachments=attachments
                ),
                request=request,
                db=db,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    async def stream():
        encoder = EventEncoder()
        yield encoder.encode(
            RunStartedEvent(thread_id=body.thread_id, run_id=body.run_id)
        )
        async for frame in project_events(
            iter_session_events(request, session_id, after=after),
            session_id,
            body.run_id,
            include_run_started=False,
        ):
            yield frame

    return StreamingResponse(
        stream(),
        media_type=EventEncoder().get_content_type(),
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
