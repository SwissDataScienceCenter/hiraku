# Workflows

Hiraku runs scientific workflows with native LangGraph. You can create a
workflow in Studio using YAML and the visual editor, or write a Python graph
for more control. Both use the same local execution, monitoring, and persistent
ACP agent sessions.

MCP gives agents access to Hiraku records, jobs, and runs. It does not start or
control the outer workflow graph.

## Create and run a workflow in Studio

Open **Studio → Workflows → New workflow** to create a definition. The visual
editor supports agent invocation steps and connections. The YAML editor edits
the same definition. Add text inputs, named agents, steps, and outputs, then
choose **Validate**, **Save and validate**, and **Run**.

To try the included example, paste
[`examples/workflows/hypothesis_refinement.yaml`](../../examples/workflows/hypothesis_refinement.yaml)
into the YAML editor. It uses one designer session to draft and refine a
hypothesis. Two other agents review the draft in parallel, and refinement
starts after both reviews finish. The example uses the `codex` harness; enable
it for the project or change the YAML to use an enabled harness.

Studio runs a workflow in its local API process. Stopping that process stops
the workflow, and Studio does not restart it automatically after a crash.
Completed and in-progress workflow events are stored for Studio monitoring.

## Write a native Python graph

Use `WorkflowContext` to connect a normal LangGraph graph to a registered Studio
project, persistent ACP sessions, checkpoints, and Studio monitoring. Define a
named agent once and reuse it from multiple graph steps.

```python
from hiraku.studio.workflow_context import WorkflowContext

async with WorkflowContext(
    project_root,
    name="Research review",
    objective=question,
) as workflow:
    workflow.define_agent("designer", agent="codex", title="Designer")
    graph = build_graph(workflow)  # an ordinary LangGraph StateGraph
    async for event in workflow.stream(graph, {"question": question}):
        print(event)
```

Call `workflow.ask()` from a LangGraph node to send a turn to a named agent.
It delegates to Hiraku's existing `AgentSessions` interface and associates
the task with the ACP session and turn for Studio inspection. The context also
provides the registered Hiraku `Project` and native checkpointing. See
[`examples/agents/langgraph_research.py`](../../examples/agents/langgraph_research.py)
for a complete graph.

LangGraph retains its normal state, routing, parallel execution, and human
interrupt features. Python workflows can also call Hiraku's scientific APIs
directly for deterministic operations such as record and job handling.

## Monitoring

Studio records workflow execution events and task associations in its local
database. The Workflows page shows execution history and a live graph view;
associated ACP sessions and turns can be opened in the existing chat views.
LangGraph checkpoints are kept under `.hiraku/langgraph-checkpoints.sqlite`
inside the project.
