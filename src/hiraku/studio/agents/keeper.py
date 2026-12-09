"""Launch and recover detached ACP session keepers."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

from filelock import FileLock, Timeout
from sqlalchemy import select

from ..database import AgentSession, ProjectRow
from .registry import AgentRegistry
from .store import AgentStore

logger = logging.getLogger(__name__)


@contextlib.asynccontextmanager
async def agent_process(
    client, command: list[str], worktree: Path, env: dict[str, str]
) -> AsyncGenerator[tuple]:
    """Spawn and supervise one ACP subprocess."""
    from acp import spawn_agent_process

    stderr = bytearray()
    reader: asyncio.Task | None = None
    setsid = shutil.which("setsid") if os.name != "nt" else None
    if setsid:
        command = [setsid, *command]

    async def drain(stream: asyncio.StreamReader) -> None:
        while chunk := await stream.read(4096):
            stderr.extend(chunk)
            del stderr[:-8192]

    try:
        async with spawn_agent_process(
            client, *command, cwd=worktree, env=env, use_unstable_protocol=True
        ) as (conn, process):
            reader = asyncio.create_task(drain(process.stderr))
            try:
                yield conn, process
            finally:
                if setsid:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGTERM)
                    await asyncio.sleep(0.5)
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGKILL)
    except Exception as exc:
        if reader is not None:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(asyncio.shield(reader), timeout=1)
        detail = stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(
            f"ACP agent {Path(command[0]).name} failed: {exc}"
            + (f"\nAgent stderr:\n{detail}" if detail else "")
        ) from exc
    finally:
        if reader is not None:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)


RECOVERABLE_STATES = {
    "starting",
    "active",
    "cancel_requested",
}


def session_directory(root: Path, session_id: str) -> Path:
    return root / ".hiraku" / "studio" / "sessions" / session_id


def read_state(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}

    state = json.loads(path.read_text(encoding="utf-8"))

    if not isinstance(state, dict):
        raise ValueError("Invalid keeper state")

    return state


def write_state(path: Path, state: dict[str, Any]) -> None:
    """Atomically replace persisted keeper state."""

    path.parent.mkdir(parents=True, exist_ok=True)

    fd, temporary = tempfile.mkstemp(
        dir=path.parent,
        prefix=".owner-",
        suffix=".tmp",
    )

    temporary_path = Path(temporary)

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(state, stream)
            stream.flush()
            os.fsync(stream.fileno())

        os.replace(temporary_path, path)

    finally:
        temporary_path.unlink(missing_ok=True)


def keeper_running(directory: Path) -> bool:
    """Check whether a keeper currently owns the session lock."""

    lock = FileLock(str(directory / "keeper.lock"))

    try:
        with lock.acquire(timeout=0):
            return False
    except Timeout:
        return True


def _spawn_keeper(
    *,
    database: Path,
    root: Path,
    session_id: str,
    agent: str,
    command: list[str],
    resume: bool,
) -> None:
    """Spawn a keeper. Caller must hold the launch lock."""

    directory = session_directory(root, session_id)
    directory.mkdir(parents=True, exist_ok=True)

    environment = {
        **os.environ,
        "HIRAKU_STUDIO_DATABASE": str(database.resolve()),
        "HIRAKU_STUDIO_SESSION_ID": session_id,
        "HIRAKU_STUDIO_SESSION_ROOT": str(root.resolve()),
        "HIRAKU_STUDIO_AGENT": agent,
        "HIRAKU_STUDIO_AGENT_COMMAND": json.dumps(command),
        "HIRAKU_STUDIO_SESSION_RESUME": "1" if resume else "0",
    }

    options: dict[str, Any] = {}

    if os.name == "nt":
        options["creationflags"] = (
            subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
        )
    else:
        options["start_new_session"] = True

    with (directory / "keeper.log").open("ab") as log:
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "hiraku.studio.agents.session",
                "session-keeper",
            ],
            cwd=root,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            **options,
        )

    logger.info(
        "Launched ACP keeper: session=%s agent=%s pid=%s resume=%s",
        session_id,
        agent,
        process.pid,
        resume,
    )


def start_keeper(
    *,
    database: Path,
    root: Path,
    session_id: str,
    agent: str,
    command: list[str],
    resume: bool = False,
) -> bool:
    """Launch a detached keeper if one is not already running."""

    if not command:
        raise ValueError("Agent command cannot be empty")

    directory = session_directory(root, session_id)
    directory.mkdir(parents=True, exist_ok=True)

    launch_lock = FileLock(str(directory / "launch.lock"))

    try:
        with launch_lock.acquire(timeout=0):
            if keeper_running(directory):
                return False

            _spawn_keeper(
                database=database,
                root=root,
                session_id=session_id,
                agent=agent,
                command=command,
                resume=resume,
            )

            return True

    except Timeout:
        logger.debug(
            "Keeper launch already in progress: %s",
            session_id,
        )
        return False


def _interrupt(
    store: AgentStore,
    session_id: str,
    state_path: Path,
    state: dict[str, Any],
    reason: str,
) -> None:
    """Persist a session interruption and its diagnostic reason."""

    state["status"] = "interrupted"

    write_state(state_path, state)

    store.status(
        session_id,
        "interrupted",
        state.get("native_session_id"),
        state.get("worktree_path"),
    )

    store.event(
        session_id,
        "session.interrupted",
        {"reason": reason},
    )

    logger.info(
        "Interrupted ACP session %s: %s",
        session_id,
        reason,
    )


def recover_keepers(
    *,
    store: AgentStore,
    database: Path,
    registry: AgentRegistry,
) -> None:
    """Reconcile persisted sessions with detached keeper processes."""

    with store.sessions() as db:
        sessions = [
            (
                session.id,
                session.agent,
                session.status,
                Path(root),
            )
            for session, root in db.execute(
                select(AgentSession, ProjectRow.root_path)
                .join(
                    ProjectRow,
                    AgentSession.project_id == ProjectRow.id,
                )
                .where(AgentSession.status.in_(RECOVERABLE_STATES))
            )
        ]

    for session_id, agent, _status, root in sessions:
        try:
            _recover_keeper(
                store=store,
                database=database,
                registry=registry,
                root=root,
                session_id=session_id,
                agent=agent,
            )
        except Exception:
            logger.exception(
                "Could not recover ACP session %s",
                session_id,
            )


def _recover_keeper(
    *,
    store: AgentStore,
    database: Path,
    registry: AgentRegistry,
    root: Path,
    session_id: str,
    agent: str,
) -> None:
    directory = session_directory(root, session_id)
    directory.mkdir(parents=True, exist_ok=True)

    state_path = directory / "owner.json"
    launch_lock = FileLock(str(directory / "launch.lock"))

    try:
        with launch_lock.acquire(timeout=0):
            if keeper_running(directory):
                return

            # Re-read the authoritative status after taking the lock.
            with store.sessions() as db:
                session = db.get(AgentSession, session_id)

                if session is None:
                    return

                status = session.status

            if status not in RECOVERABLE_STATES:
                return

            try:
                state = read_state(state_path)
            except (OSError, ValueError):
                _interrupt(
                    store,
                    session_id,
                    state_path,
                    {},
                    "Invalid keeper recovery state",
                )
                return

            if status == "cancel_requested":
                state["status"] = "cancelled"
                write_state(state_path, state)

                store.status(
                    session_id,
                    "cancelled",
                    state.get("native_session_id"),
                    state.get("worktree_path"),
                )
                return

            if not state:
                _interrupt(
                    store,
                    session_id,
                    state_path,
                    state,
                    "Keeper recovery state is missing",
                )
                return

            if state.get("status") != "active":
                _interrupt(
                    store,
                    session_id,
                    state_path,
                    state,
                    "Keeper stopped before session became active",
                )
                return

            if (
                state.get("inflight_event_ids")
                or state.get("pending_permissions")
                or state.get("pending_elicitations")
            ):
                _interrupt(
                    store,
                    session_id,
                    state_path,
                    state,
                    "Keeper stopped during an unresolved operation",
                )
                return

            if not state.get("native_session_id"):
                _interrupt(
                    store,
                    session_id,
                    state_path,
                    state,
                    "Native ACP session ID is missing",
                )
                return

            if state.get("resume_attempted"):
                _interrupt(
                    store,
                    session_id,
                    state_path,
                    state,
                    "Previous recovery attempt did not succeed",
                )
                return

            command = registry.resolve(agent)

            if not command:
                _interrupt(
                    store,
                    session_id,
                    state_path,
                    state,
                    f"Agent '{agent}' is unavailable",
                )
                return

            state["resume_attempted"] = True
            write_state(state_path, state)

            try:
                _spawn_keeper(
                    database=database,
                    root=root,
                    session_id=session_id,
                    agent=agent,
                    command=command,
                    resume=True,
                )
            except OSError:
                _interrupt(
                    store,
                    session_id,
                    state_path,
                    state,
                    "Failed to launch recovery keeper",
                )
                raise

    except Timeout:
        logger.debug(
            "Keeper recovery already in progress: %s",
            session_id,
        )
