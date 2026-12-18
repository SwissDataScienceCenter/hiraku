"""Run ACP sessions in their detached keeper process."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any
from uuid import uuid4

from acp.experimental import v2

from .client import HirakuClient
from .client_v2 import HirakuClientV2
from .keeper import session_directory as _session_directory
from .protocol import negotiated_agent, session_protocol_version

logger = logging.getLogger(__name__)


def _serialize_config_options(options: list[Any]) -> list[dict[str, Any]]:
    """Serialize SDK config options using ACP's wire field names."""
    return [option.model_dump(mode="json", by_alias=True) for option in options]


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
                "Install its supported ACP executable or configure its "
                "supported command override."
            },
        )
        return
    try:
        state = store.runtime_state(session_id)
        if state and (
            state.get("inflight_command_id")
            or state.get("pending_permissions")
            or state.get("pending_elicitations")
        ):
            store.status(
                session_id,
                "interrupted",
                state.get("native_session_id"),
                state.get("worktree_path"),
            )
            return
        worktree = (
            Path(state["worktree_path"])
            if state.get("worktree_path")
            else (_session_worktree(root, session_id))
        )
        state.update(
            session_id=session_id,
            agent=task["agent"],
            worktree_path=str(worktree),
            status="starting",
        )
        store.update_runtime(session_id, state)
        asyncio.run(_run_acp(store, command, worktree, session_id, state))
    except Exception as exc:
        with contextlib.suppress(ValueError):
            state = store.runtime_state(session_id)
        if state and state.get("native_session_id"):
            state["status"] = "interrupted"
            store.update_runtime(session_id, state)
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


async def _run_acp(
    store,
    command: list[str],
    worktree: Path,
    studio_session_id: str,
    state: dict,
) -> None:
    from acp.schema import (
        AllowedOutcome,
        BlobResourceContents,
        DeniedOutcome,
        EmbeddedResourceContentBlock,
        EnvVariable,
        ImageContentBlock,
        McpServerStdio,
        TextContentBlock,
    )

    pending: dict[str, asyncio.Future[dict]] = {}
    pending_elicitations: dict[str, asyncio.Future[dict]] = {}
    update_lock = asyncio.Lock()
    active_reply: list[tuple[str | None, str]] = []
    root_session_id: str | None = None
    active_prompt_id: str | None = None
    active_v2_tracker: dict | None = None
    restoring_v1 = False
    session_config_options = []
    config_options_by_session: dict[str, list] = {}

    async def emit(kind: str, payload: dict, delivery_id: str | None = None) -> None:
        await asyncio.to_thread(
            store.event, studio_session_id, kind, payload, delivery_id
        )

    async def on_update(session_id: str, update: object) -> None:
        nonlocal active_v2_tracker
        update_kind = getattr(update, "session_update", None)
        if restoring_v1 and update_kind in {
            "user_message_chunk",
            "agent_message_chunk",
            "agent_thought_chunk",
            "tool_call",
            "tool_call_update",
            "plan",
        }:
            return
        if (
            protocol_version == 2
            and session_id == root_session_id
            and active_v2_tracker
        ):
            message_id = getattr(update, "message_id", None)
            if update_kind == "user_message_chunk":
                active_v2_tracker["message_id"] = message_id
            if message_id:
                message_commands = state.setdefault("native_message_commands", {})
                message_commands[message_id] = active_v2_tracker["command_id"]
                state["last_native_message_command"] = active_v2_tracker["command_id"]
                store.update_runtime(studio_session_id, state)
            if update_kind == "state_update":
                current_state = getattr(update, "state", "unknown")
                if current_state == "running":
                    active_v2_tracker["running"] = True
                elif current_state == "idle" and active_v2_tracker["running"]:
                    active_v2_tracker["stop_reason"] = getattr(
                        update, "stop_reason", None
                    )
                    if not active_v2_tracker["done"].done():
                        active_v2_tracker["done"].set_result(None)
        if getattr(update, "session_update", None) == "agent_message_chunk":
            content = getattr(update, "content", None)
            if session_id == root_session_id:
                message_id = getattr(update, "message_id", None)
                text = getattr(content, "text", "")
                if active_reply and active_reply[-1][0] == message_id:
                    active_reply[-1] = (message_id, active_reply[-1][1] + text)
                else:
                    active_reply.append((message_id, text))
        nonlocal session_config_options
        config_option_update = (
            getattr(update, "session_update", None) == "config_option_update"
        )
        updated_options = getattr(update, "config_options", None)
        if config_option_update and updated_options is not None:
            config_options_by_session[session_id] = updated_options
            if session_id == root_session_id:
                session_config_options = updated_options
        native_payload = update.model_dump(
            mode="json",
            by_alias=True,
            **({"exclude_unset": True} if protocol_version == 2 else {}),
        )
        payload = dict(native_payload)
        payload["acp_session_id"] = session_id
        payload["protocol_version"] = protocol_version
        payload["hiraku_session_id"] = studio_session_id
        payload["_hiraku"] = {
            "protocol_version": protocol_version,
            "session_id": studio_session_id,
            "native_session_id": session_id,
            "command_id": (
                active_v2_tracker.get("command_id")
                if active_v2_tracker
                else state.get("native_message_commands", {}).get(
                    getattr(update, "message_id", None),
                    state.get("last_native_message_command", active_prompt_id),
                )
            ),
            "native_message_id": (
                getattr(update, "message_id", None)
                if update_kind == "user_message_chunk"
                else None
            ),
        }
        if active_prompt_id:
            payload["client_id"] = active_prompt_id
        async with update_lock:
            update_delivery = str(uuid4())
            if protocol_version == 2:
                canonical = json.dumps(
                    native_payload, sort_keys=True, separators=(",", ":")
                )
                update_delivery = (
                    "acp:v2:" + hashlib.sha256(canonical.encode()).hexdigest()
                )
            await emit(
                getattr(update, "session_update", "update"), payload, update_delivery
            )
            if (
                config_option_update
                and updated_options is not None
                and (root_session_id is None or session_id == root_session_id)
            ):
                await emit(
                    "session_config_options",
                    {
                        "acp_session_id": session_id,
                        "options": _serialize_config_options(updated_options),
                    },
                    str(uuid4()),
                )

    async def on_permission(
        session_id: str, tool_call: object, options: list, **kwargs
    ):
        permission_id = str(uuid4())
        future: asyncio.Future[dict] = asyncio.get_running_loop().create_future()
        pending[permission_id] = future
        state.setdefault("pending_permissions", []).append(permission_id)
        store.update_runtime(studio_session_id, state)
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
            from acp.schema import RequestPermissionResponse

            return RequestPermissionResponse(
                outcome=(
                    AllowedOutcome(option_id=decision["option_id"])
                    if decision.get("option_id") is not None
                    else DeniedOutcome()
                )
            )
        finally:
            pending.pop(permission_id, None)
            state["pending_permissions"].remove(permission_id)
            store.update_runtime(studio_session_id, state)

    async def on_auth_status(state: str, **kwargs) -> None:
        await emit("auth_status", {"state": state}, str(uuid4()))

    async def on_permission_v2(
        session_id, title, options, description=None, subject=None
    ):
        permission_id = str(uuid4())
        future = asyncio.get_running_loop().create_future()
        pending[permission_id] = future
        state.setdefault("pending_permissions", []).append(permission_id)
        store.update_runtime(studio_session_id, state)
        await emit(
            "permission_request",
            {
                "permission_id": permission_id,
                "acp_session_id": session_id,
                "title": title,
                "description": description,
                "subject": subject.model_dump(
                    mode="json", by_alias=True, exclude_unset=True
                )
                if subject
                else None,
                "options": [
                    option.model_dump(mode="json", by_alias=True, exclude_unset=True)
                    for option in options
                ],
            },
            permission_id,
        )
        try:
            decision = await future
            outcome = (
                v2.schema.SelectedPermissionOutcome(option_id=decision["option_id"])
                if decision.get("option_id")
                else v2.schema.CancelledPermissionOutcome()
            )
            return v2.schema.RequestPermissionResponse(outcome=outcome)
        finally:
            pending.pop(permission_id, None)
            state["pending_permissions"].remove(permission_id)
            store.update_runtime(studio_session_id, state)

    async def on_elicitation_v2(message, mode, **kwargs):
        elicitation_id = str(uuid4())
        request_id = (
            kwargs.get("request_id") or f"session:{kwargs.get('session_id', '')}"
        )
        future = asyncio.get_running_loop().create_future()
        pending_elicitations[elicitation_id] = future
        state.setdefault("pending_elicitations", []).append(elicitation_id)
        store.update_runtime(studio_session_id, state)
        await emit(
            "elicitation_request",
            {
                "elicitation_id": elicitation_id,
                "request_id": str(request_id),
                "message": message,
                "mode": mode,
                "session_id": kwargs.get("session_id"),
                "tool_call_id": kwargs.get("tool_call_id"),
                "requested_schema": kwargs.get("requested_schema").model_dump(
                    mode="json", by_alias=True, exclude_unset=True
                )
                if kwargs.get("requested_schema")
                else None,
            },
            elicitation_id,
        )
        try:
            response = await future
        finally:
            pending_elicitations.pop(elicitation_id, None)
            state["pending_elicitations"].remove(elicitation_id)
            store.update_runtime(studio_session_id, state)
        if response["action"] == "cancel":
            return v2.schema.CancelElicitationResponse()
        if response["action"] == "decline":
            return v2.schema.DeclineElicitationResponse()
        return v2.schema.AcceptElicitationResponse(content=response.get("content"))

    async def on_elicitation(message: str, mode: object, **kwargs):
        from acp.schema import (
            AcceptElicitationResponse,
            CancelElicitationResponse,
            DeclineElicitationResponse,
        )

        elicitation_id = str(uuid4())
        request_id = getattr(mode, "request_id", None) or (
            f"session:{getattr(mode, 'session_id', kwargs.get('session_id', ''))}"
        )
        future: asyncio.Future[dict] = asyncio.get_running_loop().create_future()
        pending_elicitations[elicitation_id] = future
        state.setdefault("pending_elicitations", []).append(elicitation_id)
        store.update_runtime(studio_session_id, state)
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
            store.update_runtime(studio_session_id, state)
        if response["action"] == "cancel":
            return CancelElicitationResponse()
        if response["action"] == "decline":
            return DeclineElicitationResponse()
        return AcceptElicitationResponse(content=response.get("content"))

    protocol_version = session_protocol_version(
        state.get("protocol_version"),
        has_native_session=bool(state.get("native_session_id")),
        enable_v2=bool(os.environ.get("HIRAKU_STUDIO_ACP_V2")),
    )
    agent_client_v2 = HirakuClientV2(
        on_update, on_permission_v2, on_auth_status, on_elicitation_v2
    )
    agent_client_v1 = HirakuClient(
        on_update, on_permission, on_auth_status, on_elicitation
    )

    uv = sys.executable
    mcp_env = [
        EnvVariable(
            name="HIRAKU_STUDIO_DATABASE",
            value=os.environ["HIRAKU_STUDIO_DATABASE"],
        ),
        EnvVariable(name="HIRAKU_STUDIO_SESSION_ID", value=studio_session_id),
        EnvVariable(
            name="HIRAKU_STUDIO_SESSION_ROOT",
            value=str(worktree.parent.parent.parent.parent),
        ),
    ]
    mcp_v1 = McpServerStdio(
        name="hiraku",
        command=uv,
        args=["-m", "hiraku.cli", "mcp", "serve"],
        env=mcp_env,
    )
    mcp_v2 = v2.schema.StdioMcpServer(
        name="hiraku",
        command=uv,
        args=["-m", "hiraku.cli", "mcp", "serve"],
        env=[
            v2.schema.EnvVariable(name=item.name, value=item.value) for item in mcp_env
        ],
    )
    agent_env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("HIRAKU_STUDIO_")
    }

    async with negotiated_agent(
        agent_client_v2,
        agent_client_v1,
        command,
        worktree,
        agent_env,
        protocol_version=protocol_version,
    ) as (conn, process, protocol_version, initialized):
        try:
            async with asyncio.timeout(_ACP_SETUP_TIMEOUT):
                if protocol_version == 2:
                    capabilities = (
                        initialized.capabilities or v2.schema.AgentCapabilities()
                    )

                    state["protocol_version"] = protocol_version
                    state["protocol_capabilities"] = capabilities.model_dump(
                        mode="json", by_alias=True, exclude_unset=True
                    )
                    store.update_runtime(studio_session_id, state)

                    if capabilities.session is None:
                        raise RuntimeError("ACP agent does not support sessions")

                    session_mcp = capabilities.session.mcp
                    mcp_servers = (
                        [mcp_v2]
                        if session_mcp is not None and session_mcp.stdio is not None
                        else []
                    )
                    if not mcp_servers:
                        await emit(
                            "agent_notice",
                            {
                                "message": (
                                    "ACP v2 agent did not advertise stdio MCP "
                                    "support; Hiraku MCP tools are unavailable."
                                ),
                                "protocol_version": 2,
                            },
                        )

                    if state.get("native_session_id"):
                        native_id = state["native_session_id"]
                        root_session_id = native_id

                        response = await conn.resume_session(
                            cwd=str(worktree),
                            session_id=native_id,
                            mcp_servers=mcp_servers,
                            replay_from=v2.schema.ReplayFromStart(),
                        )
                    else:
                        response = await conn.new_session(
                            cwd=str(worktree),
                            mcp_servers=mcp_servers,
                        )
                        native_id = response.session_id

                else:
                    capabilities = initialized.agent_capabilities
                    state["protocol_version"] = protocol_version
                    state["protocol_capabilities"] = capabilities.model_dump(
                        mode="json", by_alias=True, exclude_unset=True
                    )
                    store.update_runtime(studio_session_id, state)

                    if state.get("native_session_id"):
                        if not capabilities.load_session:
                            raise RuntimeError(
                                "This ACP agent cannot restore its saved session"
                            )

                        native_id = state["native_session_id"]
                        root_session_id = native_id

                        restoring_v1 = True
                        try:
                            response = await conn.load_session(
                                cwd=str(worktree),
                                session_id=native_id,
                                mcp_servers=[mcp_v1],
                            )
                        finally:
                            restoring_v1 = False
                    else:
                        response = await conn.new_session(
                            cwd=str(worktree),
                            mcp_servers=[mcp_v1],
                        )
                        native_id = response.session_id
        except TimeoutError as exc:
            raise RuntimeError(
                f"ACP setup did not finish within {_ACP_SETUP_TIMEOUT} seconds"
            ) from exc
        root_session_id = native_id
        capability_model = capabilities
        capabilities_payload = (
            capability_model.model_dump(mode="json", by_alias=True)
            if hasattr(capability_model, "model_dump")
            else {}
        )
        await emit(
            "agent_capabilities",
            {
                "acp_session_id": native_id,
                "protocol_version": initialized.protocol_version,
                "capabilities": capabilities_payload,
                "auth_methods": [
                    method.model_dump(mode="json", by_alias=True, exclude_unset=True)
                    for method in (initialized.auth_methods or [])
                ],
                "_hiraku": {
                    "protocol_version": protocol_version,
                    "session_id": studio_session_id,
                    "native_session_id": native_id,
                },
            },
        )
        logger.debug("ACP initialized event stored")
        session_config_options = config_options_by_session.get(
            native_id,
            getattr(response, "config_options", None) or session_config_options,
        )
        state.update(
            status="active",
            native_session_id=native_id,
            protocol_version=initialized.protocol_version,
        )
        logger.debug("ACP runtime state updating")
        store.update_runtime(studio_session_id, state)
        logger.debug("ACP runtime state updated")
        await emit(
            "session_config_options",
            {
                "acp_session_id": native_id,
                "options": _serialize_config_options(session_config_options),
            },
        )
        await asyncio.to_thread(
            store.status, studio_session_id, "active", native_id, str(worktree)
        )
        after = state.get("inbox_after", 0)
        prompt_tasks: set[asyncio.Task] = set()
        prompt_lock = asyncio.Lock()
        queued_prompt_ids: set[str] = set()
        cancelled_prompt_ids: set[str] = set()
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
            nonlocal active_prompt_id, active_v2_tracker
            delivery_id = client_id or f"event:{event_id}"
            command_status = "failed"
            prompt_capabilities = (
                capabilities.session.prompt
                if protocol_version == 2 and capabilities.session
                else capabilities.prompt_capabilities
            )
            supports_images = bool(prompt_capabilities and prompt_capabilities.image)
            supports_embedded = bool(
                prompt_capabilities and prompt_capabilities.embedded_context
            )
            async with prompt_lock:
                if protocol_version == 1 and client_id:
                    queued_prompt_ids.discard(client_id)
                    if client_id in cancelled_prompt_ids:
                        cancelled_prompt_ids.discard(client_id)
                        await emit(
                            "prompt_complete",
                            {
                                "stop_reason": "cancelled",
                                "outcome": "cancelled",
                                "client_id": client_id,
                            },
                            f"completion:{delivery_id}",
                        )
                        state["inflight_event_ids"].remove(event_id)
                        store.update_runtime(studio_session_id, state)
                        await asyncio.to_thread(
                            store.finish_command, event_id, "cancelled"
                        )
                        return
                active_reply.clear()
                active_prompt_id = client_id
                try:
                    text_type = (
                        v2.schema.TextContentBlock
                        if protocol_version == 2
                        else TextContentBlock
                    )
                    image_type = (
                        v2.schema.ImageContentBlock
                        if protocol_version == 2
                        else ImageContentBlock
                    )
                    resource_type = (
                        v2.schema.EmbeddedResourceContentBlock
                        if protocol_version == 2
                        else EmbeddedResourceContentBlock
                    )
                    blob_type = (
                        v2.schema.BlobResourceContents
                        if protocol_version == 2
                        else BlobResourceContents
                    )
                    prompt = [text_type(text=text)] if text else []
                    for attachment in attachments or []:
                        attachment_name = attachment["name"]
                        prompt.append(
                            text_type(text=f"Attached file: {attachment_name}")
                        )
                        for part in attachment["content"]:
                            if part["type"] == "text":
                                prompt.append(text_type(text=part["text"]))
                            elif part["type"] == "image":
                                if not supports_images:
                                    raise RuntimeError(
                                        "This ACP agent does not support image input"
                                    )
                                prompt.append(
                                    image_type(
                                        data=part["data"], mime_type=part["mime_type"]
                                    )
                                )
                            else:
                                if not supports_embedded:
                                    raise RuntimeError(
                                        "This ACP agent does not support embedded files"
                                    )
                                prompt.append(
                                    resource_type(
                                        resource=blob_type(
                                            blob=part["data"],
                                            mime_type=part["mime_type"],
                                            uri=f"hiraku://attachment/{attachment['id']}",
                                        )
                                    )
                                )
                    if protocol_version == 2:
                        tracker = {
                            "done": asyncio.get_running_loop().create_future(),
                            "running": False,
                            "message_id": None,
                            "stop_reason": None,
                            "command_id": delivery_id,
                        }
                        active_v2_tracker = tracker
                        response = await conn.prompt(
                            native_id,
                            prompt,
                            field_meta={"hiraku": {"command_id": delivery_id}},
                        )
                        tracker["message_id"] = response.message_id
                        await tracker["done"]
                        stop_reason = tracker["stop_reason"]
                    else:
                        response = await conn.prompt(native_id, prompt)
                        stop_reason = response.stop_reason
                except Exception as exc:
                    kind = "error"
                    payload = {"message": str(exc), "client_id": client_id}
                    if client_id:
                        if active_reply:
                            with contextlib.suppress(Exception):
                                await asyncio.to_thread(
                                    store.message,
                                    studio_session_id,
                                    "\n\n".join(text for _, text in active_reply),
                                    f"assistant:{delivery_id}",
                                )
                        elif not active_reply:
                            with contextlib.suppress(Exception):
                                await asyncio.to_thread(
                                    store.message,
                                    studio_session_id,
                                    f"Error: {exc}",
                                    f"assistant:{delivery_id}",
                                )
                except asyncio.CancelledError:
                    if active_reply:
                        with contextlib.suppress(Exception):
                            await asyncio.to_thread(
                                store.message,
                                studio_session_id,
                                "\n\n".join(text for _, text in active_reply),
                                f"assistant:{delivery_id}",
                            )
                    raise
                else:
                    command_status = "completed"
                    kind = "prompt_complete"
                    outcome = {
                        "end_turn": "completed",
                        "cancelled": "cancelled",
                        "refusal": "refused",
                        "max_tokens": "limit_exceeded",
                        "max_turn_requests": "limit_exceeded",
                    }.get(stop_reason, "unknown")
                    payload = {
                        "stop_reason": stop_reason,
                        "outcome": outcome,
                        "client_id": client_id,
                        **(
                            {
                                "native_message_id": tracker["message_id"],
                                "protocol_version": 2,
                            }
                            if protocol_version == 2
                            else {}
                        ),
                    }
                    if active_reply:
                        await asyncio.to_thread(
                            store.message,
                            studio_session_id,
                            "\n\n".join(text for _, text in active_reply),
                            f"assistant:{delivery_id}",
                        )
                finally:
                    active_v2_tracker = None
                    active_prompt_id = None
                await emit(
                    kind,
                    payload,
                    f"completion:{delivery_id}",
                )
                state["inflight_event_ids"].remove(event_id)
                store.update_runtime(studio_session_id, state)
                await asyncio.to_thread(
                    store.finish_command,
                    event_id,
                    "cancelled" if cancelled else command_status,
                )

        async def configure(payload: dict, event_id: int) -> None:
            nonlocal session_config_options
            command_status = "failed"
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
                if selected is not None and getattr(selected, "type", None) == "select":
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
                if updated.config_options is not None:
                    session_config_options = updated.config_options
                await emit(
                    "session_config_options",
                    {
                        "options": [
                            option.model_dump(mode="json", by_alias=True)
                            for option in session_config_options
                        ],
                        "acp_session_id": native_id,
                    },
                )
                command_status = "completed"
            finally:
                state["inflight_event_ids"].remove(event_id)
                store.update_runtime(studio_session_id, state)
                await asyncio.to_thread(
                    store.finish_command,
                    event_id,
                    "cancelled" if cancelled else command_status,
                )

        async def cancel_native(target: str) -> None:
            async with asyncio.timeout(_ACP_CONTROL_TIMEOUT):
                if protocol_version == 2:
                    await conn.cancel_session(target)
                else:
                    await conn.cancel(target)

        try:
            while process.returncode is None:
                if task_errors:
                    raise RuntimeError("ACP command task failed") from task_errors[0]
                events = await asyncio.to_thread(store.inbox, studio_session_id, after)
                for event in events:
                    event_id = event["id"]
                    if not await asyncio.to_thread(store.claim_command, event_id):
                        continue
                    payload = event["payload"]
                    kind = event["kind"]
                    if kind in {"prompt", "config_option"}:
                        state.setdefault("inflight_event_ids", []).append(event_id)
                        state["inflight_command_id"] = str(event_id)
                        store.update_runtime(studio_session_id, state)
                        if kind == "prompt":
                            if protocol_version == 1 and payload.get("client_id"):
                                queued_prompt_ids.add(payload["client_id"])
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
                        elif (
                            protocol_version == 1
                            and payload["client_id"] in queued_prompt_ids
                        ):
                            cancelled_prompt_ids.add(payload["client_id"])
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
                            future.set_result(payload)
                    elif kind == "elicitation_response":
                        future = pending_elicitations.get(payload["elicitation_id"])
                        if future and not future.done():
                            future.set_result(payload)
                    else:
                        logger.warning("Unknown ACP inbox operation: %s", kind)
                    if kind not in {"prompt", "config_option"}:
                        await asyncio.to_thread(
                            store.finish_command, event_id, "completed"
                        )
                    after = event_id
                    state["inbox_after"] = after
                    state["inflight_command_id"] = None
                    store.update_runtime(studio_session_id, state)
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
            can_close = protocol_version == 2 or (
                capabilities.session_capabilities
                and capabilities.session_capabilities.close
            )
            if cancelled and can_close:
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
        store.update_runtime(studio_session_id, state)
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
            store.keeper(session_id, os.getpid())
            task = {
                "id": session_id,
                "agent": os.environ["HIRAKU_STUDIO_AGENT"],
                "command": json.loads(os.environ["HIRAKU_STUDIO_AGENT_COMMAND"]),
            }
            _run_agent_session(store, root, task)
    except Timeout:
        logger.info("Keeper already running for %s", session_id)
    finally:
        store.keeper(session_id, None)
        engine.dispose()


if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "session-keeper":
    _keeper_main()
