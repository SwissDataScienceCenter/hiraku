"""Persistent ACP agent sessions and local harness management."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .runtime import AgentSessions


def __getattr__(name: str):
    if name == "AgentSessions":
        from .runtime import AgentSessions

        return AgentSessions
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = ["AgentSessions"]
