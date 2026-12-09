"""Run ACP sessions in their detached keeper process."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

from .client import HirakuClient
from .keeper import agent_process as _agent_process
from .keeper import session_directory as _session_directory

logger = logging.getLogger(__name__)
_ACP_SETUP_TIMEOUT = 60
_ACP_CONTROL_TIMEOUT = 10


def _session_worktree(root: Path, session_id: str) -> Path:
    worktree = root / ".hiraku" / "studio" / "worktrees" / session_id
    worktree.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "-C", str(root), "worktree", "add", "--detach", str(worktree), "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    )
    shutil.copy2(root / "hiraku.yml", worktree / "hiraku.yml")
    for skills in (".agents/skills", ".claude/skills"):
        source = root / skills
        if source.is_dir():
            shutil.copytree(source, worktree / skills, dirs_exist_ok=True)
    return worktree


def _run_agent_session(store, root: Path, task: dict) -> None:
    session_id = task["id"]
    command = task.get("command")
    worktree: Path | None = None
    state: dict | None = None
    if not command:
        store.status(session_id, "failed")
        store.event(
            session_id,
            "error",
            {
                "message": f"ACP command for {task['agent']} is unavailable. "
                "Install its ACP executable or configure "
                "HIRAKU_STUDIO_<NAME>_ACP_COMMAND."
            },
        )
        return
    try:
        directory = _session_directory(root, session_id)
        state_path = directory / "owner.json"
        state = json.loads(state_path.read_text()) if state_path.exists() else None
        if state and (
            state.get("inflight_event_ids")
            or state.get("pending_permissions")
            or state.get("pending_elicitations")
        ):
            state["status"] = "interrupted"
            _write_session_state(state_path, state)
            store.status(
                session_id,
                "interrupted",
                state.get("native_session_id"),
                state.get("worktree_path"),
            )
            return
        worktree = (
            Path(state["worktree_path"])
            if state
            else _session_worktree(root, session_id)
        )
        state = state or {
            "session_id": session_id,
            "agent": task["agent"],
            "worktree_path": str(worktree),
            "status": "starting",
            "inbox_after": 0,
        }
        _write_session_state(state_path, state)
        asyncio.run(_run_acp(store, command, worktree, session_id, state, state_path))
    except Exception as exc:
        state_path = _session_directory(root, session_id) / "owner.json"
        if state_path.is_file():
            with contextlib.suppress(OSError, ValueError):
                state = json.loads(state_path.read_text(encoding="utf-8"))
        if state and state.get("native_session_id"):
            state["status"] = "interrupted"
            _write_session_state(state_path, state)
            status = "interrupted"
        else:
            status = "failed"
        message = (
            "ACP support is missing from this Hiraku installation; reinstall "
            "Hiraku and restart Studio."
            if isinstance(exc, ModuleNotFoundError) and exc.name == "acp"
            else str(exc)
        )
        store.status(
            session_id,
            status,
            state.get("native_session_id") if state else None,
            str(worktree) if worktree else None,
        )
        store.event(session_id, "error", {"message": message})
        logger.exception("ACP session %s failed", session_id)


def _write_session_state(path: Path, state: dict) -> None:
    from ...io import atomic_write

    atomic_write(path, json.dumps(state))


async def _run_acp(
    store,
    command: list[str],
    worktree: Path,
    studio_session_id: str,
    state: dict,
    state_path: Path,
) -> None:
    from acp import PROTOCOL_VERSION
    from acp.schema import (
        AllowedOutcome,
        BlobResourceContents,
        ClientCapabilities,
        DeniedOutcome,
        ElicitationCapabilities,
        ElicitationFormCapabilities,
        EmbeddedResourceContentBlock,
        EnvVariable,
        ImageContentBlock,
        McpServerStdio,
        SubagentCapabilities,
        TextContentBlock,
    )

    pending: dict[str, asyncio.Future[str]] = {}
    pending_elicitations: dict[str, asyncio.Future[dict]] = {}
    update_lock = asyncio.Lock()
    active_reply: list[str] = []
    root_session_id: str | None = None
    active_prompt_id: str | None = None
    session_config_options = []

    async def emit(kind: str, payload: dict, delivery_id: str | None = None) -> None:
        await asyncio.to_thread(
            store.event, studio_session_id, kind, payload, delivery_id
        )

    async def on_update(session_id: str, update: object) -> None:
        if getattr(update, "session_update", None) == "agent_message_chunk":
            content = getattr(update, "content", None)
            if session_id == root_session_id:
                active_reply.append(getattr(content, "text", ""))
        nonlocal session_config_options
        if (
            session_id == root_session_id
            and getattr(update, "session_update", None) == "config_option_update"
        ):
            session_config_options = update.config_options or []
        payload = update.model_dump(mode="json", by_alias=True)
        payload["acp_session_id"] = session_id
        if active_prompt_id:
            payload["client_id"] = active_prompt_id
        async with update_lock:
            await emit(
                getattr(update, "session_update", "update"), payload, str(uuid4())
            )

    async def on_permission(
        session_id: str, tool_call: object, options: list, **kwargs
    ):
        permission_id = str(uuid4())
        future: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        pending[permission_id] = future
        state.setdefault("pending_permissions", []).append(permission_id)
        _write_session_state(state_path, state)
        await emit(
            "permission_request",
            {
                "permission_id": permission_id,
                "acp_session_id": session_id,
                "tool_call": tool_call.model_dump(mode="json", by_alias=True),
                "options": [
                    option.model_dump(mode="json", by_alias=True) for option in options
                ],
            },
            permission_id,
        )
        try:
            decision = await future
            allowed = next(
                (option for option in options if option.kind == "allow_once"), None
            )
            if allowed is None:
                allowed = next(
                    (
                        option
                        for option in options
                        if option.kind.startswith("allow")
                        and option.kind != "allow_always"
                    ),
                    None,
                )
            from acp.schema import RequestPermissionResponse

            return RequestPermissionResponse(
                outcome=(
                    AllowedOutcome(option_id=allowed.option_id)
                    if decision == "allow" and allowed is not None
                    else DeniedOutcome()
                )
            )
        finally:
            pending.pop(permission_id, None)
            state["pending_permissions"].remove(permission_id)
            _write_session_state(state_path, state)

    async def on_auth_status(state: str, **kwargs) -> None:
        await emit("auth_status", {"state": state}, str(uuid4()))

    async def on_elicitation(message: str, mode: object, **kwargs):
        from acp.schema import AcceptElicitationResponse, DeclineElicitationResponse

        elicitation_id = str(uuid4())
        request_id = getattr(mode, "request_id", None) or (
            f"session:{getattr(mode, 'session_id', kwargs.get('session_id', ''))}"
        )
        future: asyncio.Future[dict] = asyncio.get_running_loop().create_future()
        pending_elicitations[elicitation_id] = future
        state.setdefault("pending_elicitations", []).append(elicitation_id)
        _write_session_state(state_path, state)
        await emit(
            "elicitation_request",
            {
                "elicitation_id": elicitation_id,
                "request_id": str(request_id),
                "message": message,
                "mode": mode.model_dump(mode="json", by_alias=True),
            },
            elicitation_id,
        )
        try:
            response = await future
        finally:
            pending_elicitations.pop(elicitation_id, None)
            state["pending_elicitations"].remove(elicitation_id)
            _write_session_state(state_path, state)
        if response["action"] != "accept":
            return DeclineElicitationResponse()
        return AcceptElicitationResponse(content=response.get("content"))

    agent_client = HirakuClient(
        on_update, on_permission, on_auth_status, on_elicitation
    )
    uv = sys.executable
    mcp = McpServerStdio(
        name="hiraku",
        command=uv,
        args=["-m", "hiraku.cli", "mcp", "serve"],
        env=[
            EnvVariable(
                name="HIRAKU_STUDIO_DATABASE",
                value=os.environ["HIRAKU_STUDIO_DATABASE"],
            ),
            EnvVariable(name="HIRAKU_STUDIO_SESSION_ID", value=studio_session_id),
            EnvVariable(
                name="HIRAKU_STUDIO_SESSION_ROOT",
                value=str(worktree.parent.parent.parent.parent),
            ),
        ],
    )
    agent_env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("HIRAKU_STUDIO_")
    }
    async with _agent_process(agent_client, command, worktree, agent_env) as (
        conn,
        process,
    ):
        try:
            async with asyncio.timeout(_ACP_SETUP_TIMEOUT):
                initialized = await conn.initialize(
                    protocol_version=PROTOCOL_VERSION,
                    client_capabilities=ClientCapabilities(
                        subagents=SubagentCapabilities(),
                        elicitation=ElicitationCapabilities(
                            form=ElicitationFormCapabilities()
                        ),
                    ),
                )
                capabilities = initialized.agent_capabilities
                if state.get("native_session_id"):
                    if not capabilities.load_session:
                        raise RuntimeError(
                            "This ACP agent cannot restore its saved session"
                        )
                    native_id = state["native_session_id"]
                    root_session_id = native_id
                    response = await conn.load_session(
                        cwd=str(worktree), session_id=native_id, mcp_servers=[mcp]
                    )
                else:
                    response = await conn.new_session(
                        cwd=str(worktree), mcp_servers=[mcp]
                    )
                    native_id = response.session_id
        except TimeoutError as exc:
            raise RuntimeError(
                f"ACP setup did not finish within {_ACP_SETUP_TIMEOUT} seconds"
            ) from exc
        root_session_id = native_id
        session_config_options = (
            getattr(response, "config_options", None) or session_config_options
        )
        state.update(status="active", native_session_id=native_id)
        _write_session_state(state_path, state)
        await emit(
            "session_config_options",
            {
                "acp_session_id": native_id,
                "options": [
                    option.model_dump(mode="json", by_alias=True)
                    for option in session_config_options
                ],
            },
        )
        await asyncio.to_thread(
            store.status, studio_session_id, "active", native_id, str(worktree)
        )
        after = state.get("inbox_after", 0)
        prompt_tasks: set[asyncio.Task] = set()
        prompt_lock = asyncio.Lock()
        cancelled = False
        task_errors: list[BaseException] = []

        def task_done(task: asyncio.Task) -> None:
            prompt_tasks.discard(task)
            if not task.cancelled() and (error := task.exception()) is not None:
                task_errors.append(error)

        def schedule(coro) -> None:
            task = asyncio.create_task(coro)
            prompt_tasks.add(task)
            task.add_done_callback(task_done)

        async def run_prompt(
            text: str,
            client_id: str | None,
            event_id: int,
            attachments: list[dict] | None = None,
        ) -> None:
            nonlocal active_prompt_id
            delivery_id = client_id or f"event:{event_id}"
            prompt_capabilities = capabilities.prompt_capabilities
            supports_images = bool(prompt_capabilities and prompt_capabilities.image)
            supports_embedded = bool(
                prompt_capabilities and prompt_capabilities.embedded_context
            )
            async with prompt_lock:
                active_reply.clear()
                active_prompt_id = client_id
                try:
                    prompt = [TextContentBlock(text=text)] if text else []
                    for attachment in attachments or []:
                        attachment_name = attachment["name"]
                        prompt.append(
                            TextContentBlock(text=f"Attached file: {attachment_name}")
                        )
                        for part in attachment["content"]:
                            if part["type"] == "text":
                                prompt.append(TextContentBlock(text=part["text"]))
                            elif part["type"] == "image":
                                if not supports_images:
                                    raise RuntimeError(
                                        "This ACP agent does not support image input"
                                    )
                                prompt.append(
                                    ImageContentBlock(
                                        data=part["data"], mime_type=part["mime_type"]
                                    )
                                )
                            else:
                                if not supports_embedded:
                                    raise RuntimeError(
                                        "This ACP agent does not support embedded files"
                                    )
                                prompt.append(
                                    EmbeddedResourceContentBlock(
                                        resource=BlobResourceContents(
                                            blob=part["data"],
                                            mime_type=part["mime_type"],
                                            uri=f"hiraku://attachment/{attachment['id']}",
                                        )
                                    )
                                )
                    response = await conn.prompt(native_id, prompt)
                except Exception as exc:
                    kind = "error"
                    payload = {"message": str(exc), "client_id": client_id}
                    if client_id:
                        with contextlib.suppress(Exception):
                            await asyncio.to_thread(
                                store.chat_message,
                                studio_session_id,
                                f"Error: {exc}",
                                f"assistant:{delivery_id}",
                            )
                else:
                    kind = "prompt_complete"
                    payload = {
                        "stop_reason": response.stop_reason,
                        "client_id": client_id,
                    }
                    if active_reply:
                        await asyncio.to_thread(
                            store.chat_message,
                            studio_session_id,
                            "".join(active_reply),
                            f"assistant:{delivery_id}",
                        )
                finally:
                    active_prompt_id = None
                await emit(
                    kind,
                    payload,
                    f"completion:{delivery_id}",
                )
                state["inflight_event_ids"].remove(event_id)
                _write_session_state(state_path, state)

        async def configure(payload: dict, event_id: int) -> None:
            nonlocal session_config_options
            try:
                selected = next(
                    (
                        option
                        for option in session_config_options
                        if option.id == payload.get("config_id")
                    ),
                    None,
                )
                choices = []
                if selected is not None and selected.type == "select":
                    for choice in selected.options:
                        choices.extend(getattr(choice, "options", [choice]))
                if selected is None or not any(
                    choice.value == payload.get("value") for choice in choices
                ):
                    await emit(
                        "config_option_error",
                        {
                            "message": "Unsupported session option",
                            "options": [
                                option.model_dump(mode="json", by_alias=True)
                                for option in session_config_options
                            ],
                        },
                    )
                    return
                try:
                    async with prompt_lock:
                        async with asyncio.timeout(_ACP_CONTROL_TIMEOUT):
                            updated = await conn.set_config_option(
                                selected.id, native_id, payload["value"]
                            )
                except Exception as exc:
                    await emit(
                        "config_option_error",
                        {
                            "message": str(exc),
                            "options": [
                                option.model_dump(mode="json", by_alias=True)
                                for option in session_config_options
                            ],
                        },
                    )
                    return
                session_config_options = (
                    updated.config_options or session_config_options
                )
                await emit(
                    "session_config_options",
                    {
                        "options": [
                            option.model_dump(mode="json", by_alias=True)
                            for option in (updated.config_options or [])
                        ]
                    },
                )
            finally:
                state["inflight_event_ids"].remove(event_id)
                _write_session_state(state_path, state)

        async def cancel_native(target: str) -> None:
            async with asyncio.timeout(_ACP_CONTROL_TIMEOUT):
                await conn.cancel(target)

        try:
            while process.returncode is None:
                if task_errors:
                    raise RuntimeError("ACP command task failed") from task_errors[0]
                events = await asyncio.to_thread(store.inbox, studio_session_id, after)
                for event in events:
                    event_id = event["id"]
                    payload = event["payload"]
                    kind = event["kind"]
                    if kind in {"prompt", "config_option"}:
                        state.setdefault("inflight_event_ids", []).append(event_id)
                        _write_session_state(state_path, state)
                        if kind == "prompt":
                            schedule(
                                run_prompt(
                                    payload.get("text", ""),
                                    payload.get("client_id"),
                                    event_id,
                                    payload.get("attachments", []),
                                )
                            )
                        else:
                            schedule(configure(payload, event_id))
                    elif kind == "cancel_prompt":
                        if payload["client_id"] == active_prompt_id:
                            await cancel_native(native_id)
                    elif kind == "cancel":
                        cancelled = True
                        with contextlib.suppress(Exception):
                            await cancel_native(native_id)
                        break
                    elif kind == "native_child_cancel":
                        await cancel_native(payload["acp_session_id"])
                    elif kind == "permission_response":
                        future = pending.get(payload["permission_id"])
                        if future and not future.done():
                            future.set_result(payload["decision"])
                    elif kind == "elicitation_response":
                        future = pending_elicitations.get(payload["elicitation_id"])
                        if future and not future.done():
                            future.set_result(payload)
                    else:
                        logger.warning("Unknown ACP inbox operation: %s", kind)
                    after = event_id
                    state["inbox_after"] = after
                    _write_session_state(state_path, state)
                if cancelled:
                    break
                await asyncio.sleep(0.2)
        finally:
            unresolved = bool(
                state.get("inflight_event_ids") or pending or pending_elicitations
            )
            for future in [*pending.values(), *pending_elicitations.values()]:
                if not future.done():
                    future.cancel()
            tasks = list(prompt_tasks)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if (
                cancelled
                and capabilities.session_capabilities
                and capabilities.session_capabilities.close
            ):
                with contextlib.suppress(Exception):
                    async with asyncio.timeout(_ACP_CONTROL_TIMEOUT):
                        await conn.close_session(native_id)

        final_status = (
            "cancelled"
            if cancelled
            else "interrupted"
            if unresolved
            else "completed"
            if process.returncode == 0
            else "failed"
        )
        state.update(status=final_status)
        state.pop("inflight_event_ids", None)
        state.pop("pending_permissions", None)
        state.pop("pending_elicitations", None)
        _write_session_state(state_path, state)
        await asyncio.to_thread(
            store.status,
            studio_session_id,
            final_status,
            native_id,
            str(worktree),
        )
        if final_status == "failed":
            await emit(
                "error",
                {"message": f"ACP agent exited with code {process.returncode}"},
            )


def _keeper_main() -> None:
    from filelock import FileLock, Timeout
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker

    from .store import AgentStore

    session_id = os.environ["HIRAKU_STUDIO_SESSION_ID"]
    root = Path(os.environ["HIRAKU_STUDIO_SESSION_ROOT"])
    engine = create_engine(
        f"sqlite:///{os.environ['HIRAKU_STUDIO_DATABASE']}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(engine, "connect")
    def configure_sqlite(connection, _record) -> None:
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.close()

    store = AgentStore(sessionmaker(engine, expire_on_commit=False))
    directory = _session_directory(root, session_id)
    directory.mkdir(parents=True, exist_ok=True)
    try:
        with FileLock(str(directory / "keeper.lock"), timeout=0):
            state_path = directory / "owner.json"
            state = json.loads(state_path.read_text()) if state_path.exists() else {}
            task = {
                "id": session_id,
                "agent": state.get("agent") or os.environ["HIRAKU_STUDIO_AGENT"],
                "command": json.loads(os.environ["HIRAKU_STUDIO_AGENT_COMMAND"]),
            }
            _run_agent_session(store, root, task)
    except Timeout:
        logger.info("Keeper already running for %s", session_id)
    finally:
        engine.dispose()


if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "session-keeper":
    _keeper_main()
