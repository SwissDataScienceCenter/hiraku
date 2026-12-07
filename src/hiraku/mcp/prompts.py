"""MCP prompts for Hiraku research records."""

from __future__ import annotations

import json

from mcp.server.mcpserver import MCPServer

from ..project import Project


def register_prompts(server: MCPServer, project: Project) -> None:
    """Register prompts grounded in project records."""

    @server.prompt(title="Propose implementation")
    def propose_implementation(record_id: str, related_record_ids: str = "") -> str:
        """Ground a proposal in a record and comma-separated related records."""
        record = project.vault.load(record_id)
        related = [
            project.vault.load(identifier.strip())
            for identifier in related_record_ids.split(",")
            if identifier.strip()
        ]
        evidence = "\n\n".join(f"## {item.id}\n{item.markdown}" for item in related)
        return (
            "Propose the next implementation for this research record. Cite the "
            "curated evidence, distinguish observations from assumptions, and "
            "describe validation before making changes. Discover other records "
            "through hiraku://catalog when needed.\n\n"
            f"Record: {json.dumps(record.model_dump(mode='json'))}\n\n"
            f"Related records:\n{evidence}"
        )
