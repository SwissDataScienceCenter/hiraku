"""Negotiate ACP protocol versions with the official SDK clients."""

from __future__ import annotations

import asyncio
import contextlib
import os
import shutil
import signal
from collections.abc import AsyncGenerator
from pathlib import Path

from acp import PROTOCOL_VERSION, connect_to_agent, spawn_stdio_transport
from acp.experimental import v2


def _is_v1_initialization(message: dict) -> bool:
    """Accept only a complete, schema-valid ACP v1 initialize response."""
    if message.get("id") != 0 or not isinstance(message.get("result"), dict):
        return False
    try:
        response = __import__("acp.schema", fromlist=["InitializeResponse"])
        initialized = response.InitializeResponse.model_validate(message["result"])
    except Exception:
        return False
    return initialized.protocol_version == PROTOCOL_VERSION


def _explicit_version_rejection(message: dict) -> bool:
    error = message.get("error")
    if not isinstance(error, dict):
        return False
    text = str(error.get("message", "")).lower()
    return "protocol version" in text and any(
        phrase in text
        for phrase in ("unsupported", "not supported", "incompatible", "expected")
    )


def session_protocol_version(
    persisted_version: int | None, *, has_native_session: bool, enable_v2: bool
) -> int | None:
    """Choose v1 by default, probe when opted in, and pin restored sessions."""
    if persisted_version is not None:
        return persisted_version
    if has_native_session:
        return 1
    return None if enable_v2 else 1


@contextlib.asynccontextmanager
async def negotiated_agent(
    client_v2,
    client_v1,
    command: list[str],
    cwd: Path,
    env: dict[str, str],
    *,
    protocol_version: int | None = None,
    setup_timeout: float = 60,
) -> AsyncGenerator[tuple[object, object, int, object], None]:
    """Initialize with ACP v2, restarting as ACP v1 only on proven incompatibility.

    ``protocol_version`` pins recovery to the version previously persisted for
    that native session. A new session passes ``None`` and negotiates v2 first.
    """
    if protocol_version not in (None, 1, 2):
        raise ValueError("ACP protocol version must be 1, 2, or None")
    versions = [protocol_version] if protocol_version else [2, 1]
    setsid = shutil.which("setsid") if os.name != "nt" else None
    spawn_command = [setsid, *command] if setsid else command

    for selected in versions:
        v1_response: dict = {}
        stderr = bytearray()

        def observe(event, response=v1_response) -> None:
            message = getattr(event, "message", {})
            if getattr(getattr(event, "direction", None), "value", None) != "incoming":
                return
            if _is_v1_initialization(message) or _explicit_version_rejection(message):
                response.update(message)

        try:
            async with spawn_stdio_transport(
                spawn_command[0], *spawn_command[1:], cwd=cwd, env=env
            ) as (reader, writer, process):

                async def drain_stderr(tail=stderr) -> None:
                    if process.stderr is None:
                        return
                    while chunk := await process.stderr.read(4096):
                        tail.extend(chunk)
                        del tail[:-8192]

                stderr_task = asyncio.create_task(drain_stderr())
                conn = (
                    v2.connect_to_agent(client_v2, writer, reader, observers=[observe])
                    if selected == 2
                    else connect_to_agent(
                        client_v1,
                        writer,
                        reader,
                        use_unstable_protocol=True,
                    )
                )
                try:
                    if selected == 2:
                        async with asyncio.timeout(setup_timeout):
                            initialized = await conn.initialize(
                                protocol_version=v2.PROTOCOL_VERSION,
                                info=v2.schema.Implementation(
                                    name="hiraku", version="0.1.0"
                                ),
                                capabilities=v2.schema.ClientCapabilities(
                                    elicitation=v2.schema.ElicitationCapabilities(
                                        form=v2.schema.ElicitationFormCapabilities()
                                    )
                                ),
                            )
                    else:
                        from acp.schema import (
                            ClientCapabilities,
                            ElicitationCapabilities,
                            ElicitationFormCapabilities,
                            SubagentCapabilities,
                        )

                        async with asyncio.timeout(setup_timeout):
                            initialized = await conn.initialize(
                                protocol_version=PROTOCOL_VERSION,
                                client_capabilities=ClientCapabilities(
                                    subagents=SubagentCapabilities(),
                                    elicitation=ElicitationCapabilities(
                                        form=ElicitationFormCapabilities()
                                    ),
                                ),
                            )
                    yield conn, process, selected, initialized
                    return
                except BaseException:
                    await conn.close()
                    raise
                finally:
                    stderr_task.cancel()
                    await asyncio.gather(stderr_task, return_exceptions=True)
                    if setsid and process.returncode is None:
                        with contextlib.suppress(ProcessLookupError):
                            os.killpg(process.pid, signal.SIGTERM)
                        try:
                            await asyncio.wait_for(process.wait(), timeout=0.5)
                        except TimeoutError:
                            with contextlib.suppress(ProcessLookupError):
                                os.killpg(process.pid, signal.SIGKILL)
        except Exception as exc:
            if selected != 2 or protocol_version is not None:
                raise
            # Downgrade is restricted to an SDK-observed valid v1 initialize
            # response or an explicit protocol-version rejection.
            if not v1_response:
                detail = stderr.decode("utf-8", errors="replace").strip()
                if detail:
                    raise RuntimeError(
                        f"ACP v2 initialization failed: {exc}\nAgent stderr:\n{detail}"
                    ) from exc
                raise
