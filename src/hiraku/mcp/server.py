"""Local MCP stdio server for a single Hiraku project."""

from __future__ import annotations

import importlib.metadata
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import (
    ResourceError,
    ToolError,
    UnexpectedResourceError,
    UnexpectedToolError,
)
from pydantic import ValidationError as PydanticValidationError

from ..errors import HirakuError
from ..project import Project
from .prompts import register_prompts
from .resources import register_resources
from .tools import register_studio_tools, register_tools

INSTRUCTIONS = """\
Hiraku manages records, tracked runs, and jobs.
Records are stored in a local project vault as markdown files with a YAML front matter.
It allows to run, submit, monitor, and manage jobs.
Native workflows run through Studio or Python; MCP tools provide access to the
records, jobs, and runs those workflows use.
In a Hiraku Studio chat, use native ACP subagents for same-agent parallel research.
Use agent_session_spawn when a task needs another agent, direct steering,
independent persistence, or its own Hiraku MCP access.
"""


class ProjectMCP(MCPServer):
    async def call_tool(
        self, name: str, arguments: dict[str, Any], context: Any = None
    ) -> Any:
        try:
            return await super().call_tool(name, arguments, context)
        except UnexpectedToolError as exc:
            # The SDK hides unexpected messages; Hiraku's validation errors
            # tell the agent how to correct its call.
            cause = exc.__cause__
            if isinstance(cause, HirakuError | PydanticValidationError):
                raise ToolError(str(cause)) from cause
            raise

    async def read_resource(self, uri: Any, context: Any = None) -> Any:
        try:
            contents = await super().read_resource(uri, context)
        except UnexpectedResourceError as exc:
            # As for tools, keep the reason a Hiraku resource is unavailable.
            if isinstance(exc.__cause__, HirakuError):
                raise ResourceError(str(exc.__cause__)) from exc.__cause__
            raise
        return contents


def create_server(project: Project | None = None) -> ProjectMCP:
    """Create a stdio-capable server bound to a discovered or supplied project.

    The MCP SDK is a regular Hiraku dependency. Resources are read afresh on
    each request so external edits and tool mutations remain visible.
    """
    project = project or Project.discover()
    server = ProjectMCP(
        name="Hiraku",
        title="Hiraku MCP Server",
        description="Local MCP stdio server for a single Hiraku project.",
        instructions=INSTRUCTIONS,
        version=importlib.metadata.version("hiraku"),
    )
    register_tools(server, project)
    register_studio_tools(server)
    register_resources(server, project)
    register_prompts(server, project)
    return server
