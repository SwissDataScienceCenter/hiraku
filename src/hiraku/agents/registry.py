"""Discover and resolve local ACP agents."""

from __future__ import annotations

import os
import re
import shlex
import shutil
from dataclasses import dataclass
from enum import StrEnum

_AGENT_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,99}$")


class AgentStatus(StrEnum):
    INSTALLED = "installed"
    CONFIGURED = "configured"
    LAUNCHABLE = "launchable"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class AgentSpec:
    name: str
    executable: str
    args: tuple[str, ...] = ()
    package: str | None = None


@dataclass(frozen=True)
class AgentInfo:
    id: str
    name: str
    status: AgentStatus
    command: tuple[str, ...] | None
    registered: bool = False
    source: str | None = None
    reason: str | None = None


AGENT_SPECS = {
    "codex": AgentSpec("Codex", "codex-acp", package="@agentclientprotocol/codex-acp"),
    "claude": AgentSpec(
        "Claude Code",
        "claude-agent-acp",
        package="@agentclientprotocol/claude-agent-acp",
    ),
    "opencode": AgentSpec("OpenCode", "opencode", ("acp",)),
    "antigravity": AgentSpec("Antigravity", "agy", ("acp",)),
}


class AgentRegistry:
    """Cached local harness discovery; ``refresh`` performs filesystem checks."""

    def __init__(self) -> None:
        self._snapshot: dict[str, AgentInfo] | None = None

    def _inspect(self, agent: str) -> AgentInfo:
        spec = AGENT_SPECS.get(agent)
        name = spec.name if spec else agent
        override = os.environ.get(
            f"HIRAKU_STUDIO_{agent.upper().replace('-', '_')}_ACP_COMMAND"
        )
        if override:
            try:
                command = shlex.split(override)
            except ValueError:
                command = []
            if command and (executable := shutil.which(command[0])):
                return AgentInfo(
                    agent,
                    name,
                    AgentStatus.CONFIGURED,
                    (executable, *command[1:]),
                    registered=spec is not None,
                    source="custom_command",
                )
            return AgentInfo(
                agent,
                name,
                AgentStatus.UNAVAILABLE,
                None,
                registered=spec is not None,
                source="custom_command",
                reason=(
                    f"Configured executable "
                    f"{command[0] if command else override!r} was not found"
                ),
            )

        if spec is None or not _AGENT_ID.fullmatch(agent):
            return AgentInfo(
                agent,
                name,
                AgentStatus.UNAVAILABLE,
                None,
                reason="No registered harness or command is configured",
            )
        if executable := shutil.which(spec.executable):
            return AgentInfo(
                agent,
                name,
                AgentStatus.INSTALLED,
                (executable, *spec.args),
                registered=True,
                source="executable",
            )

        if spec.package:
            if executable := shutil.which("bunx"):
                return AgentInfo(
                    agent,
                    name,
                    AgentStatus.LAUNCHABLE,
                    (
                        executable,
                        "--package",
                        spec.package,
                        spec.executable,
                        *spec.args,
                    ),
                    registered=True,
                    source="package_manager",
                    reason=f"Will fetch {spec.package} when launched through bunx",
                )
            if executable := shutil.which("npx"):
                return AgentInfo(
                    agent,
                    name,
                    AgentStatus.LAUNCHABLE,
                    (executable, "--yes", spec.package, *spec.args),
                    registered=True,
                    source="package_manager",
                    reason=f"Will fetch {spec.package} when launched through npx",
                )
        return AgentInfo(
            agent,
            name,
            AgentStatus.UNAVAILABLE,
            None,
            registered=True,
            reason=(
                f"Install {spec.executable} or configure "
                f"HIRAKU_STUDIO_{agent.upper().replace('-', '_')}_ACP_COMMAND"
            ),
        )

    def refresh(self) -> dict[str, AgentInfo]:
        agents = {agent: self._inspect(agent) for agent in AGENT_SPECS}
        from ..persistence.storage import studio_preferences

        if studio_preferences().get("auto_discover_agents", True) is not False:
            prefix, suffix = "HIRAKU_STUDIO_", "_ACP_COMMAND"
            for key, command in os.environ.items():
                if key.startswith(prefix) and key.endswith(suffix) and command.strip():
                    agent = key[len(prefix) : -len(suffix)].lower().replace("_", "-")
                    if _AGENT_ID.fullmatch(agent):
                        agents.setdefault(agent, self._inspect(agent))
        self._snapshot = agents
        return dict(agents)

    def snapshot(self) -> dict[str, AgentInfo]:
        if self._snapshot is None:
            return self.refresh()
        return dict(self._snapshot)

    def inspect(self, agent: str) -> AgentInfo:
        snapshot = self.snapshot()
        return snapshot.get(agent) or AgentInfo(
            agent,
            agent,
            AgentStatus.UNAVAILABLE,
            None,
            reason=(
                "Harness is not in the current discovery snapshot; refresh discovery"
            ),
        )

    def resolve(self, agent: str) -> list[str] | None:
        info = self.inspect(agent)
        return list(info.command) if info.command else None

    def available(self) -> dict[str, AgentInfo]:
        return self.snapshot()

    def available_ids(self) -> set[str]:
        return {
            agent
            for agent, info in self.available().items()
            if info.status is not AgentStatus.UNAVAILABLE
        }

    def enabled_by_default(self, agent: str) -> bool:
        return self.inspect(agent).status in {
            AgentStatus.INSTALLED,
            AgentStatus.CONFIGURED,
        }

    def statuses(self) -> dict[str, str]:
        return {
            agent: info.status.value
            if info.status is not AgentStatus.UNAVAILABLE
            else AgentStatus.UNAVAILABLE.value
            for agent, info in self.available().items()
        }
