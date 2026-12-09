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


AGENT_SPECS = {
    "codex": AgentSpec("Codex", "codex-acp", package="@agentclientprotocol/codex-acp"),
    "claude": AgentSpec(
        "Claude Code",
        "claude-agent-acp",
        package="@agentclientprotocol/claude-agent-acp",
    ),
    "opencode": AgentSpec("OpenCode", "opencode", ("acp",), package="@opencode/cli"),
    "antigravity": AgentSpec("Antigravity", "agy", ("acp",)),
}


class AgentRegistry:
    def inspect(self, agent: str) -> AgentInfo:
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
                    agent, name, AgentStatus.INSTALLED, (executable, *command[1:])
                )
            return AgentInfo(agent, name, AgentStatus.UNAVAILABLE, None)

        if spec is None or not _AGENT_ID.fullmatch(agent):
            return AgentInfo(agent, name, AgentStatus.UNAVAILABLE, None)
        if executable := shutil.which(spec.executable):
            return AgentInfo(
                agent, name, AgentStatus.INSTALLED, (executable, *spec.args)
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
                )
            if executable := shutil.which("npx"):
                return AgentInfo(
                    agent,
                    name,
                    AgentStatus.LAUNCHABLE,
                    (executable, "--yes", spec.package, *spec.args),
                )
        return AgentInfo(agent, name, AgentStatus.UNAVAILABLE, None)

    def resolve(self, agent: str) -> list[str] | None:
        info = self.inspect(agent)
        return list(info.command) if info.command else None

    def available(self) -> dict[str, AgentInfo]:
        agents = {agent: self.inspect(agent) for agent in AGENT_SPECS}
        from ..storage import studio_preferences

        if studio_preferences().get("auto_discover_agents", True) is False:
            return agents
        prefix, suffix = "HIRAKU_STUDIO_", "_ACP_COMMAND"
        for key, command in os.environ.items():
            if key.startswith(prefix) and key.endswith(suffix) and command.strip():
                agent = key[len(prefix) : -len(suffix)].lower().replace("_", "-")
                if _AGENT_ID.fullmatch(agent):
                    agents.setdefault(agent, self.inspect(agent))
        return agents

    def installed(self) -> set[str]:
        return {
            agent
            for agent, info in self.available().items()
            if info.status is AgentStatus.INSTALLED
        }

    def available_ids(self) -> set[str]:
        return {
            agent
            for agent, info in self.available().items()
            if info.status is not AgentStatus.UNAVAILABLE
        }

    def statuses(self) -> dict[str, str]:
        return {
            agent: info.status.value
            if info.status is not AgentStatus.UNAVAILABLE
            else AgentStatus.UNAVAILABLE.value
            for agent, info in self.available().items()
        }
