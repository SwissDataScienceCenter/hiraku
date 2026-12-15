"""Native LangGraph definitions, execution context, and monitoring."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .context import WorkflowContext


def __getattr__(name: str):
    if name == "WorkflowContext":
        from .context import WorkflowContext

        return WorkflowContext
    if name in {"Workflows", "associate_current_task", "graph_topology"}:
        from . import monitor

        return getattr(monitor, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "WorkflowContext",
    "Workflows",
    "associate_current_task",
    "graph_topology",
]
