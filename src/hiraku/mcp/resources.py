"""MCP resources for Hiraku records and workflows."""

from __future__ import annotations

import json
from urllib.parse import unquote

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ResourceError

from ..project import Project
from ..workflows.langgraph import workflow_ids, workflow_mermaid


def register_resources(server: MCPServer, project: Project) -> None:
    """Register record and workflow resources."""

    @server.resource("hiraku://catalog", mime_type="application/json")
    def catalog() -> str:
        """List current OKF record IDs."""
        return json.dumps([record.id for record in project.vault.list()])

    @server.resource("hiraku://records/{record_id}", mime_type="application/json")
    def record_resource(record_id: str) -> str:
        record = project.vault.load(unquote(record_id))
        return json.dumps(record.model_dump(mode="json"))

    path = project.path

    def current_project() -> Project:
        return Project.load(path)

    @server.resource(
        "hiraku://workflows/{workflow_id}",
        name="workflow",
        description="Markdown definition for a project LangGraph workflow",
        mime_type="text/markdown",
    )
    def workflow_resource(workflow_id: str) -> str:
        current = current_project()
        if workflow_id not in workflow_ids(project=current):
            raise ResourceError(f"Unknown workflow {workflow_id!r}")
        markdown_path = current.workflows_dir / workflow_id / "workflow.md"
        if not markdown_path.is_file():
            return ""
        return markdown_path.read_text(encoding="utf-8").strip()

    @server.resource(
        "hiraku://workflows/{workflow_id}/graph",
        name="workflow_graph",
        description="LangGraph workflow topology as Mermaid text",
        mime_type="text/vnd.mermaid",
    )
    def workflow_graph_resource(workflow_id: str) -> str:
        return workflow_mermaid(workflow_id, project=current_project())
