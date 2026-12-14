import asyncio

import pytest

from hiraku.agents.runtime import SessionHandle, TurnResult
from hiraku.workflows.context import WorkflowContext


@pytest.mark.parametrize(
    ("outcome", "message"),
    [
        ("cancelled", "cancelled"),
        ("refused", "refused"),
        ("limit_exceeded", "limit_exceeded"),
        ("interrupted", "interrupted"),
        ("failed", "failed"),
    ],
)
def test_workflow_ask_propagates_non_successful_agent_outcomes(
    monkeypatch, outcome, message
):
    async def run():
        context = WorkflowContext("project", workflow_id="workflow")
        context.project_id = "project-id"

        class Sessions:
            async def ask(self, **_kwargs):
                status = (
                    outcome
                    if outcome in {"failed", "interrupted", "cancelled"}
                    else "completed"
                )
                stop = {
                    "cancelled": "cancelled",
                    "refused": "refusal",
                    "limit_exceeded": "max_tokens",
                }.get(outcome, "end_turn")
                return TurnResult("session", "turn", "partial reply", status, stop)

        context.sessions = Sessions()

        async def session(_name):
            return SessionHandle("session")

        context._agent_session = session
        monkeypatch.setattr(
            "hiraku.workflows.context.get_config",
            lambda: {"configurable": {"__pregel_task_id": "task"}},
        )
        monkeypatch.setattr(
            "hiraku.workflows.context.associate_current_task", lambda **_kwargs: None
        )
        with pytest.raises(RuntimeError, match=message):
            await context.ask("agent", "prompt", step_id="step")

    asyncio.run(run())


def test_workflow_ask_returns_response_when_agent_turn_completes(monkeypatch):
    async def run():
        context = WorkflowContext("project", workflow_id="workflow")
        context.project_id = "project-id"

        class Sessions:
            async def ask(self, **_kwargs):
                return TurnResult(
                    "session", "turn", "response", "completed", "end_turn"
                )

        context.sessions = Sessions()

        async def session(_name):
            return SessionHandle("session")

        context._agent_session = session
        monkeypatch.setattr(
            "hiraku.workflows.context.get_config",
            lambda: {"configurable": {"__pregel_task_id": "task"}},
        )
        monkeypatch.setattr(
            "hiraku.workflows.context.associate_current_task", lambda **_kwargs: None
        )
        assert await context.ask("agent", "prompt", step_id="step") == "response"

    asyncio.run(run())
