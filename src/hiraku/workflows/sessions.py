"""Workflow sessions: their index, event logs, and detached runners.

Each workflow session has its own checkpoint database, written only by the one
runner that advances it, so sessions run in parallel without sharing a writer.
Hiraku keeps a small JSON entry per session and an append-only event log beside
it; both are plain files that a dashboard or the harness can read at any time.

Layout under ``.hiraku/`` at the project root, with ``<name>`` the session ID
with ``:`` replaced by ``-``:

- ``checkpoints/<name>.sqlite``: the session's LangGraph checkpoints.
- ``sessions/<name>.json``: status, parent session, label, runner process.
- ``sessions/<name>.log``: output of a detached runner.
- ``events/<name>.jsonl``: one event per line, numbered per session.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from filelock import FileLock

from ..errors import ValidationError
from ..project import Project

#: Statuses of a session's runner; ``waiting`` means a person or the harness
#: has to answer an interrupt before it can go on.
STATUSES = ("queued", "running", "waiting", "completed", "failed")
FINAL = ("completed", "failed")


def file_name(session_id: str) -> str:
    """The file stem for a session ID, safe on every file system."""
    return session_id.replace(":", "-")


def _root(project: Project, folder: str) -> Path:
    directory = project.root / ".hiraku" / folder
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def checkpoint_path(project: Project, session_id: str) -> Path:
    """Return a session's own checkpoint database."""
    return _root(project, "checkpoints") / f"{file_name(session_id)}.sqlite"


def _entry_path(project: Project, session_id: str) -> Path:
    return _root(project, "sessions") / f"{file_name(session_id)}.json"


def log_path(project: Project, session_id: str) -> Path:
    """Return the output file of a session's detached runner."""
    return _root(project, "sessions") / f"{file_name(session_id)}.log"


def _events_path(project: Project, session_id: str) -> Path:
    return _root(project, "events") / f"{file_name(session_id)}.jsonl"


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def register(
    project: Project,
    session_id: str,
    workflow_id: str,
    arguments: Mapping[str, Any],
    *,
    parent: str | None = None,
    label: str | None = None,
) -> dict[str, Any]:
    """Index a new session as queued; its runner starts it from `arguments`."""
    entry = {
        "workflow_session_id": session_id,
        "workflow_id": workflow_id,
        "status": "queued",
        "parent": parent,
        "label": label,
        "arguments": dict(arguments),
        "created": _now(),
        "updated": _now(),
    }
    _write(project, entry)
    append_event(project, session_id, "session.created", parent=parent, label=label)
    return entry


def _write(project: Project, entry: dict[str, Any]) -> None:
    path = _entry_path(project, entry["workflow_session_id"])
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(entry, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def load(project: Project, session_id: str) -> dict[str, Any] | None:
    """Return a session's index entry, or None for a session without one."""
    path = _entry_path(project, session_id)
    if not path.is_file():
        return None
    entry: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return _observed(entry)


def update(project: Project, session_id: str, **fields: Any) -> dict[str, Any]:
    """Change a session's index entry, creating a minimal one if needed."""
    with FileLock(str(_entry_path(project, session_id)) + ".lock"):
        entry = load(project, session_id) or {
            "workflow_session_id": session_id,
            "workflow_id": session_id.partition(":")[0],
            "created": _now(),
        }
        entry.update(fields, updated=_now())
        _write(project, entry)
    return entry


def sessions(project: Project, *, parent: str | None = None) -> list[dict[str, Any]]:
    """List indexed sessions, oldest first, optionally only one's children."""
    directory = project.root / ".hiraku" / "sessions"
    if not directory.is_dir():
        return []
    entries = []
    for path in directory.glob("*.json"):
        try:
            entry = _observed(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
        if parent is None or entry.get("parent") == parent:
            entries.append(entry)
    return sorted(entries, key=lambda item: item.get("created", ""))


def _observed(entry: dict[str, Any]) -> dict[str, Any]:
    """Report a running session whose runner process is gone as failed."""
    if entry.get("status") == "running" and not _alive(entry):
        return {
            **entry,
            "status": "failed",
            "error": entry.get("error") or "The runner process ended unexpectedly",
        }
    return entry


def _alive(entry: Mapping[str, Any]) -> bool:
    pid = entry.get("pid")
    if not isinstance(pid, int):
        return True
    if entry.get("host") not in (None, socket.gethostname()):
        # Another machine's process cannot be checked from here.
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def append_event(
    project: Project, session_id: str, event_type: str, **fields: Any
) -> dict[str, Any]:
    """Append an event to a session's log and return it with its number."""
    path = _events_path(project, session_id)
    with FileLock(str(path) + ".lock"):
        sequence = 0
        if path.is_file():
            with path.open("rb") as stream:
                sequence = sum(1 for _ in stream)
        event = {
            "seq": sequence + 1,
            "at": _now(),
            "session": session_id,
            "type": event_type,
            **{key: value for key, value in fields.items() if value is not None},
        }
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(event, default=str) + "\n")
    return event


def events(
    project: Project, session_id: str | None = None, *, since: int = 0
) -> list[dict[str, Any]]:
    """Return logged events, of one session after `since` or of all by time."""
    directory = project.root / ".hiraku" / "events"
    if session_id is not None:
        paths = [_events_path(project, session_id)]
    elif directory.is_dir():
        paths = sorted(directory.glob("*.jsonl"))
    else:
        paths = []
    found = [
        event
        for path in paths
        for event in _read_events(path)
        if session_id is None or event.get("seq", 0) > since
    ]
    if session_id is None:
        found.sort(key=lambda event: (event.get("at", ""), event.get("seq", 0)))
    return found


def _read_events(path: Path) -> Iterator[dict[str, Any]]:
    if not path.is_file():
        return
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            try:
                yield json.loads(line)
            except ValueError:
                # A line being written right now; the next read gets it whole.
                continue


def spawn(
    project: Project,
    session_id: str,
    *,
    response: Mapping[str, Any] | None = None,
    checkpoint_id: str | None = None,
) -> int:
    """Start a detached runner that advances a session; return its process ID.

    The runner is ``hiraku workflow run``; its output goes to the session's log.
    """
    if (response is None) != (checkpoint_id is None):
        raise ValidationError("A response needs the checkpoint it answers")
    command = [
        sys.executable,
        "-c",
        "from hiraku.cli import main; main()",
        "workflow",
        "run",
        session_id,
    ]
    if response is not None and checkpoint_id is not None:
        command += [
            "--checkpoint-id",
            checkpoint_id,
            "--response",
            json.dumps(response),
        ]
    # Marked before the process starts, so a quick runner's own status wins.
    update(project, session_id, status="running", pid=None, host=socket.gethostname())
    with log_path(project, session_id).open("ab") as log:
        process = subprocess.Popen(  # noqa: S603 - fixed interpreter and arguments
            command,
            cwd=project.root,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    with FileLock(str(_entry_path(project, session_id)) + ".lock"):
        entry = load(project, session_id) or {}
        if entry.get("status") == "running" and entry.get("pid") is None:
            entry.update(pid=process.pid, updated=_now())
            _write(project, entry)
    return process.pid
