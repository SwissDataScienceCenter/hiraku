"""Project-scoped services for native LangGraph workflows."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid4, uuid5

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.config import get_config
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from ..agents.manager import AgentManager
from ..agents.runtime import AgentSessions, SessionHandle
from ..persistence.database import ProjectRow, open_database
from ..project import Project
from .monitor import Workflows, associate_current_task


class WorkflowContext(AbstractAsyncContextManager):
    """Own project lookup, ACP sessions, SQLite checkpoints, and monitoring.

    Pass a registered project root or Studio project ID. When no services are
    supplied, the context opens and closes the local Studio database itself.
    """

    def __init__(
        self,
        project: str | Path,
        *,
        name: str = "Workflow",
        objective: str = "",
        workflow_id: str | None = None,
        session_factory: sessionmaker | None = None,
        manager: AgentManager | None = None,
    ) -> None:
        self.project_ref = project
        self.name = name
        self.objective = objective
        self.workflow_id = workflow_id or str(uuid4())
        self._session_factory = session_factory
        self._manager = manager
        self._engine = None
        self._owns_engine = session_factory is None
        self._checkpointer_context = None
        self.checkpointer: AsyncSqliteSaver | None = None
        self.project: Project | None = None
        self.project_id: str | None = None
        self.sessions: AgentSessions | None = None
        self.monitor: Workflows | None = None
        self._agents: dict[str, tuple[str, str, SessionHandle | None]] = {}
        self._agent_locks: dict[str, asyncio.Lock] = {}

    async def __aenter__(self) -> WorkflowContext:
        if self._session_factory is None:
            self._engine = open_database()
            self._session_factory = sessionmaker(self._engine, expire_on_commit=False)
        with self._session_factory() as db:
            if isinstance(self.project_ref, Path) or "/" in str(self.project_ref):
                root = Path(self.project_ref).expanduser().resolve()
                row = db.scalar(
                    select(ProjectRow).where(ProjectRow.root_path == str(root))
                )
            else:
                row = db.get(ProjectRow, str(self.project_ref))
                root = Path(row.root_path) if row is not None else Path()
        if row is None:
            await self._close_engine()
            raise ValueError(
                f"Project {self.project_ref!r} is not registered in Studio; "
                "add it first"
            )
        project = Project.discover(root)
        if project.root != root:
            await self._close_engine()
            raise ValueError(f"{root} is not a Hiraku project root")
        self.project = project
        self.project_id = row.id
        if self._manager is None:
            database = self._engine.url.database if self._engine is not None else None
            self._manager = AgentManager(
                self._session_factory,
                Path(database)
                if database and database != ":memory:"
                else Path(":memory:"),
            )
        self.sessions = AgentSessions(self._manager)
        self.monitor = Workflows(self._session_factory)
        checkpoint_path = root / ".hiraku" / "langgraph-checkpoints.sqlite"
        checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        self._checkpointer_context = AsyncSqliteSaver.from_conn_string(
            str(checkpoint_path)
        )
        self.checkpointer = await self._checkpointer_context.__aenter__()
        return self

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        if self._checkpointer_context is not None:
            await self._checkpointer_context.__aexit__(exc_type, exc, traceback)
        await self._close_engine()

    async def _close_engine(self) -> None:
        if self._owns_engine and self._engine is not None:
            self._engine.dispose()
            self._engine = None

    def define_agent(self, name: str, *, agent: str, title: str | None = None) -> None:
        """Register a named ACP session used by one or more graph steps."""
        if not name or not agent:
            raise ValueError("Named workflow agents need a name and ACP harness")
        value = (agent, title or name, None)
        existing = self._agents.get(name)
        if existing is not None and existing[:2] != value[:2]:
            raise ValueError(f"Workflow agent {name!r} was configured more than once")
        self._agents.setdefault(name, value)

    async def _agent_session(self, name: str) -> SessionHandle:
        if self.sessions is None or self.project_id is None:
            raise RuntimeError("WorkflowContext must be entered before using agents")
        if name not in self._agents:
            raise ValueError(f"Unknown workflow agent {name!r}")
        lock = self._agent_locks.setdefault(name, asyncio.Lock())
        async with lock:
            agent, title, handle = self._agents[name]
            if handle is None:
                handle = await self.sessions.create(
                    project_id=self.project_id,
                    agent=agent,
                    title=title,
                    idempotency_key=f"workflow:{self.workflow_id}:agent:{name}",
                )
                self._agents[name] = (agent, title, handle)
            return handle

    async def ask(
        self,
        agent_name: str,
        text: str,
        *,
        step_id: str,
        timeout: float | None = 300,
    ) -> str:
        """Ask a named persistent ACP session and associate it to this task."""
        if self.sessions is None:
            raise RuntimeError("WorkflowContext must be entered before asking an agent")
        handle = await self._agent_session(agent_name)
        configurable = get_config().get("configurable", {})
        task_id = configurable.get("__pregel_task_id")
        if not task_id:
            raise RuntimeError("WorkflowContext.ask() must run inside a LangGraph node")
        turn_id = str(
            uuid5(
                NAMESPACE_URL,
                f"hiraku:{self.workflow_id}:{agent_name}:{step_id}:{task_id}",
            )
        )
        associate_current_task(session_id=handle.id, turn_id=turn_id)
        result = await self.sessions.ask(
            session_id=handle.id,
            text=text,
            client_id=turn_id,
            timeout=timeout,
        )
        if result.outcome != "completed":
            raise RuntimeError(
                f"Agent {agent_name!r} did not complete during {step_id!r}: "
                f"{result.outcome} (stop reason: {result.stop_reason or 'unknown'})"
            )
        return result.response

    def compile(self, builder: Any) -> Any:
        """Compile any native LangGraph builder with Hiraku's project checkpointer."""
        if self.checkpointer is None:
            raise RuntimeError("WorkflowContext must be entered before compiling")
        return builder.compile(checkpointer=self.checkpointer)

    async def stream(
        self,
        graph: Any,
        inputs: Any,
        *,
        config: Mapping[str, Any] | None = None,
        definition_snapshot: Mapping[str, Any] | None = None,
    ):
        """Run a native graph through Hiraku's existing Studio monitor."""
        if self.monitor is None or self.project_id is None:
            raise RuntimeError("WorkflowContext must be entered before streaming")
        async for event in self.monitor.stream(
            project_id=self.project_id,
            workflow_id=self.workflow_id,
            name=self.name,
            objective=self.objective,
            graph=graph,
            inputs=inputs,
            config=dict(config or {"configurable": {"thread_id": self.workflow_id}}),
            definition_snapshot=definition_snapshot,
        ):
            yield event
