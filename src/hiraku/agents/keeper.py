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
import time
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

from filelock import FileLock, Timeout
from sqlalchemy import select, update

from ..persistence.database import AgentSession, ProjectRow, SessionCommand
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


@contextlib.asynccontextmanager
async def agent_process_v2(client, command, worktree, env):
    """Spawn an ACP v2 agent using the SDK's stdio transport and connection."""
    from acp import spawn_stdio_transport
    from acp.experimental import v2

    stderr = bytearray()
    reader_task = None
    setsid = shutil.which("setsid") if os.name != "nt" else None
    if setsid:
        command = [setsid, *command]

    async def drain(stream):
        while chunk := await stream.read(4096):
            stderr.extend(chunk)
            del stderr[:-8192]

    try:
        async with spawn_stdio_transport(
            command[0], *command[1:], cwd=worktree, env=env
        ) as (reader, writer, process):
            reader_task = asyncio.create_task(drain(process.stderr))
            conn = v2.connect_to_agent(client, writer, reader)
            try:
                yield conn, process
            finally:
                await conn.close()
                if setsid:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGTERM)
                    try:
                        await asyncio.wait_for(process.wait(), 0.5)
                    except TimeoutError:
                        with contextlib.suppress(ProcessLookupError):
                            os.killpg(process.pid, signal.SIGKILL)
    except Exception as exc:
        detail = stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(
            f"ACP v2 agent {Path(command[0]).name} failed: {exc}"
            + (f"\nAgent stderr:\n{detail}" if detail else "")
        ) from exc
    finally:
        if reader_task:
            reader_task.cancel()
            await asyncio.gather(reader_task, return_exceptions=True)


RECOVERABLE_STATES = {
    "starting",
    "active",
    "cancel_requested",
    "interrupted",
    "failed",
}


def session_directory(root: Path, session_id: str) -> Path:
    return root / ".hiraku" / "studio" / "sessions" / session_id


def keeper_running(directory: Path) -> bool:
    """Check whether a keeper currently owns the session lock."""

    lock = FileLock(str(directory / "keeper.lock"))

    try:
        with lock.acquire(timeout=0):
            return False
    except Timeout:
        return True


def _wait_for_keeper(process: subprocess.Popen, directory: Path) -> None:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if keeper_running(directory):
            return
        if process.poll() is not None:
            raise RuntimeError(
                f"Keeper exited during startup with code {process.returncode}"
            )
        time.sleep(0.05)
    with contextlib.suppress(ProcessLookupError):
        process.terminate()
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=1)
    if process.poll() is None:
        process.kill()
    raise TimeoutError("Keeper did not acquire its session lock in time")


def _spawn_keeper(
    *,
    database: Path,
    root: Path,
    session_id: str,
    agent: str,
    command: list[str],
    resume: bool,
) -> subprocess.Popen:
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
                "hiraku.agents.session",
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
    return process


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

            process = _spawn_keeper(
                database=database,
                root=root,
                session_id=session_id,
                agent=agent,
                command=command,
                resume=resume,
            )

            _wait_for_keeper(process, directory)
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
    reason: str,
) -> None:
    """Persist a session interruption and its diagnostic reason."""

    state = store.runtime_state(session_id)
    store.status(
        session_id,
        "interrupted",
        state["native_session_id"],
        state["worktree_path"],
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
                native_session_id = session.native_session_id
                worktree_path = session.worktree_path
                attempts = session.recovery_attempts
                running_commands = list(
                    db.scalars(
                        select(SessionCommand.id).where(
                            SessionCommand.session_id == session_id,
                            SessionCommand.status == "running",
                        )
                    )
                )
                interrupted_commands = db.scalar(
                    select(SessionCommand.id)
                    .where(
                        SessionCommand.session_id == session_id,
                        SessionCommand.status == "interrupted",
                    )
                    .limit(1)
                )

            if status not in RECOVERABLE_STATES:
                return
            if status in {"failed", "interrupted"} and attempts > 0:
                return

            if status == "cancel_requested":
                store.status(session_id, "cancelled", native_session_id, worktree_path)
                return
            if status == "starting" and not native_session_id:
                _interrupt(
                    store, session_id, "Keeper stopped before session became active"
                )
                return
            if not native_session_id or not worktree_path:
                return
            if running_commands:
                for command_id in running_commands:
                    store.finish_command(command_id, "interrupted", "Keeper terminated")
                _interrupt(
                    store, session_id, "Keeper stopped during an unresolved command"
                )
                return
            if interrupted_commands is not None:
                return
            if attempts:
                _interrupt(
                    store, session_id, "Previous native session restoration failed"
                )
                return

            command = registry.resolve(agent)

            if not command:
                _interrupt(store, session_id, f"Agent '{agent}' is unavailable")
                return
            with store.sessions.begin() as db:
                claimed = db.execute(
                    update(AgentSession)
                    .where(
                        AgentSession.id == session_id,
                        AgentSession.status == status,
                    )
                    .values(
                        status="starting",
                        recovery_attempts=AgentSession.recovery_attempts + 1,
                    )
                )
                if claimed.rowcount != 1:
                    return

            try:
                process = _spawn_keeper(
                    database=database,
                    root=root,
                    session_id=session_id,
                    agent=agent,
                    command=command,
                    resume=True,
                )
                _wait_for_keeper(process, directory)
            except (OSError, RuntimeError, TimeoutError):
                _interrupt(store, session_id, "Failed to launch recovery keeper")
                raise

    except Timeout:
        logger.debug(
            "Keeper recovery already in progress: %s",
            session_id,
        )
