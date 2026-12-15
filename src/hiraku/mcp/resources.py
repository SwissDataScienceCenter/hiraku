"""MCP resources for Hiraku records."""

from __future__ import annotations

import json
from urllib.parse import unquote

from mcp.server.mcpserver import MCPServer

from ..project import Project


def register_resources(server: MCPServer, project: Project) -> None:
    """Register record resources."""

    @server.resource("hiraku://catalog", mime_type="application/json")
    def catalog() -> str:
        """List current OKF record IDs."""
        return json.dumps([record.id for record in project.vault.list()])

    @server.resource("hiraku://records/{record_id}", mime_type="application/json")
    def record_resource(record_id: str) -> str:
        record = project.vault.load(unquote(record_id))
        return json.dumps(record.model_dump(mode="json"))
