"""ACP v2 callbacks for Hiraku's session runtime."""

from __future__ import annotations

from typing import Any

from acp.exceptions import RequestError
from acp.experimental.v2 import Client


class HirakuClientV2(Client):
    """Forward native v2 callbacks to the durable session handlers."""

    def __init__(self, on_update, on_permission, on_auth_status, on_elicitation):
        self.on_update = on_update
        self.on_permission = on_permission
        self.on_auth_status = on_auth_status
        self.on_elicitation = on_elicitation
        self.connection = None

    def on_connect(self, conn) -> None:
        self.connection = conn

    async def session_update(self, session_id: str, update: Any, **kwargs: Any) -> None:
        await self.on_update(session_id, update)

    async def request_permission(
        self,
        session_id: str,
        title: str,
        options: list,
        description=None,
        subject=None,
        **kwargs: Any,
    ):
        return await self.on_permission(
            session_id, title, options, description=description, subject=subject
        )

    async def create_elicitation(
        self,
        message: str,
        mode: str,
        *,
        session_id=None,
        request_id=None,
        tool_call_id=None,
        requested_schema=None,
        elicitation_id=None,
        url=None,
        **kwargs: Any,
    ):
        return await self.on_elicitation(
            message,
            mode,
            session_id=session_id,
            request_id=request_id,
            tool_call_id=tool_call_id,
            requested_schema=requested_schema,
            elicitation_id=elicitation_id,
            url=url,
        )

    async def mcp_message(self, *args: Any, **kwargs: Any):
        raise RequestError.method_not_found("mcp/message")

    async def complete_elicitation(self, elicitation_id: str, **kwargs: Any) -> None:
        return None
