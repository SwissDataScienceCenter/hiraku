import logging
from collections.abc import Awaitable, Callable
from typing import Any

from acp import Client
from acp.schema import (
    PermissionOption,
    RequestPermissionResponse,
    ToolCallUpdate,
)

logger = logging.getLogger(__name__)

UpdateHandler = Callable[
    [str, Any],
    Awaitable[None],
]

PermissionHandler = Callable[
    [str, ToolCallUpdate, list[PermissionOption]],
    Awaitable[RequestPermissionResponse],
]


class HirakuClient(Client):
    """Forward ACP callbacks to the current session's event handlers."""

    def __init__(
        self,
        on_update: UpdateHandler,
        on_permission: PermissionHandler,
        on_auth_status: Callable[..., Awaitable[None]],
        on_elicitation: Callable[..., Awaitable[Any]],
    ) -> None:
        self.on_update = on_update
        self.on_permission = on_permission
        self.on_auth_status = on_auth_status
        self.on_elicitation = on_elicitation

    async def session_update(
        self,
        session_id: str,
        update: Any,
        **kwargs: Any,
    ) -> None:
        await self.on_update(session_id, update)

    async def request_permission(
        self,
        session_id: str,
        tool_call: ToolCallUpdate,
        options: list[PermissionOption],
        **kwargs: Any,
    ) -> RequestPermissionResponse:
        return await self.on_permission(session_id, tool_call, options)

    async def auth_status_update(self, *args: Any, **kwargs: Any) -> None:
        await self.on_auth_status(*args, **kwargs)

    async def create_elicitation(self, *args: Any, **kwargs: Any) -> Any:
        return await self.on_elicitation(*args, **kwargs)

    async def ext_notification(self, method: str, params: dict) -> None:
        logger.debug("ACP extension notification: %s", method)
