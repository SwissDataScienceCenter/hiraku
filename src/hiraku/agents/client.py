"""ACP client callbacks supported by Hiraku's local session runtime."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any, Literal

from acp import Client
from acp.exceptions import RequestError
from acp.interfaces import Agent
from acp.schema import (
    AuthAccount,
    CreateElicitationResponse,
    CreateTerminalResponse,
    EnvVariable,
    KillTerminalResponse,
    MessageMcpResponse,
    PermissionOption,
    ReadTextFileResponse,
    ReleaseTerminalResponse,
    RequestPermissionResponse,
    TerminalOutputResponse,
    ToolCallUpdate,
    WaitForTerminalExitResponse,
    WriteTextFileResponse,
)

logger = logging.getLogger(__name__)

UpdateHandler = Callable[[str, Any], Awaitable[None]]
PermissionHandler = Callable[
    [str, ToolCallUpdate, list[PermissionOption]],
    Awaitable[RequestPermissionResponse],
]


class HirakuClient(Client):
    """Forward supported ACP callbacks and reject unsupported client services."""

    def __init__(
        self,
        on_update: UpdateHandler,
        on_permission: PermissionHandler,
        on_auth_status: Callable[..., Awaitable[None]],
        on_elicitation: Callable[..., Awaitable[CreateElicitationResponse]],
    ) -> None:
        self.on_update = on_update
        self.on_permission = on_permission
        self.on_auth_status = on_auth_status
        self.on_elicitation = on_elicitation
        self.connection: Agent | None = None

    async def session_update(self, session_id: str, update: Any, **kwargs: Any) -> None:
        await self.on_update(session_id, update)

    async def request_permission(
        self,
        session_id: str,
        tool_call: ToolCallUpdate,
        options: list[PermissionOption],
        **kwargs: Any,
    ) -> RequestPermissionResponse:
        return await self.on_permission(session_id, tool_call, options)

    async def auth_status_update(
        self,
        state: Literal["authenticated", "unauthenticated", "not_required", "unknown"]
        | str,
        accounts: list[AuthAccount] | None = None,
        **kwargs: Any,
    ) -> None:
        await self.on_auth_status(state=state, accounts=accounts, **kwargs)

    async def create_elicitation(
        self, message: str, mode: Any, **kwargs: Any
    ) -> CreateElicitationResponse:
        return await self.on_elicitation(message, mode, **kwargs)

    async def complete_elicitation(self, elicitation_id: str, **kwargs: Any) -> None:
        logger.debug("ACP elicitation completed: %s", elicitation_id)

    async def mcp_message(
        self,
        server_id: str,
        request_id: str,
        method: str,
        params: dict[str, Any] | None = None,
        session_id: str | None = None,
        tool_call_id: str | None = None,
        **kwargs: Any,
    ) -> MessageMcpResponse:
        raise RequestError.method_not_found("mcp/message")

    async def write_text_file(
        self, session_id: str, path: str, content: str, **kwargs: Any
    ) -> WriteTextFileResponse | None:
        raise RequestError.method_not_found("fs/write_text_file")

    async def read_text_file(
        self,
        session_id: str,
        path: str,
        line: int | None = None,
        limit: int | None = None,
        **kwargs: Any,
    ) -> ReadTextFileResponse:
        raise RequestError.method_not_found("fs/read_text_file")

    async def create_terminal(
        self,
        session_id: str,
        command: str,
        args: list[str] | None = None,
        env: list[EnvVariable] | None = None,
        cwd: str | None = None,
        output_byte_limit: int | None = None,
        **kwargs: Any,
    ) -> CreateTerminalResponse:
        raise RequestError.method_not_found("terminal/create")

    async def terminal_output(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> TerminalOutputResponse:
        raise RequestError.method_not_found("terminal/output")

    async def release_terminal(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> ReleaseTerminalResponse | None:
        raise RequestError.method_not_found("terminal/release")

    async def wait_for_terminal_exit(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> WaitForTerminalExitResponse:
        raise RequestError.method_not_found("terminal/wait_for_exit")

    async def kill_terminal(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> KillTerminalResponse | None:
        raise RequestError.method_not_found("terminal/kill")

    async def ext_method(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        raise RequestError.method_not_found(method)

    async def ext_notification(self, method: str, params: dict[str, Any]) -> None:
        logger.debug("ACP extension notification: %s", method)

    def on_connect(self, conn: Agent) -> None:
        self.connection = conn
