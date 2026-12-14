def test_capability_packages_expose_public_entry_points() -> None:
    from hiraku.agents import AgentSessions
    from hiraku.agents.runtime import AgentSessions as RuntimeAgentSessions
    from hiraku.workflows import WorkflowContext
    from hiraku.workflows.context import WorkflowContext as ContextWorkflowContext

    assert AgentSessions is RuntimeAgentSessions
    assert WorkflowContext is ContextWorkflowContext
