# Workflows

Hiraku runs project-defined workflows with LangGraph. Native Python workflows
live in `hiraku/workflows/<id>/` and contain a `workflow.py` graph definition
plus an optional `workflow.md` file for editable instructions, metadata, and
defaults. Studio also supports a constrained YAML format for simple agent
workflows; Hiraku compiles those definitions to native LangGraph graphs. There
is no separate workflow execution engine.

## Run a workflow

List available graphs and start one:

```bash
hiraku workflow list
hiraku workflow graph count-steps
hiraku workflow start count-steps --arguments-file - <<'JSON'
{"count": 3}
JSON
```

`workflow graph` prints LangGraph's Mermaid view of the executable topology.
It shows implementation nodes and edges, including loops and conditional
routes.

The response includes a `workflow_session_id`. This is the LangGraph `thread_id` used to
identify the checkpointed run. Inspect it without advancing:

```bash
hiraku workflow status <workflow-session-id>
```

LangGraph checkpoints are stored in
`.hiraku/langgraph-checkpoints.sqlite` at the project root. The returned
`workflow_session_id` is the LangGraph `thread_id`, and the checkpoint ID
identifies the exact state to resume.

If the graph pauses with an interrupt, send its structured response to resume:

```bash
hiraku workflow resume <workflow-session-id> --checkpoint-id <checkpoint-id> --arguments-file - <<'JSON'
{"token": "...", "decision": "continue"}
JSON
```

Use the `checkpoint_id` returned by start or status. A stale checkpoint is
rejected, so retrying an earlier response cannot answer a later interrupt.
Resumes of the same session are serialized across local processes.

The same operations are available through MCP as `workflow_list`,
`workflow_start`, `workflow_status`, and `workflow_resume`. The MCP tools pass
workflow inputs and interrupt responses to LangGraph; the graph owns transitions
and the SQLite checkpointer owns resumable state. A run can be resumed after
restarting Hiraku as long as its project and checkpoint database remain
available.

Each workflow must expose an `input_schema()` function from `workflow.py`;
`workflow_list` includes its JSON Schema as `input_schema`. Interrupts include a
JSON Schema in `response_schema`, and may include `required_capabilities` to
describe what the agent needs for that step. The graph remains responsible for
validating inputs and interrupt responses. Capability names describe needs, not
specific tools; an executor maps them to its own tools. The included workflows
demonstrate these contracts with Pydantic models.

The collaborative workflow requires an explicit `task` record ID in its
arguments.

Workflows can declare an `approval` object in an interrupt payload. The MCP
`workflow_approval` tool presents its message and a proposed response and
gathers the standard approve, revise, or stop decision without depending on a
particular workflow or step name. Supply the workflow session ID and current
interrupt ID, then pass the result to `workflow_resume`. The graph checks the
decision before processing the workflow response. This is a cooperative
workflow convention:
callers can submit decisions directly and must be trusted. MCP elicitation does
not restrict other tools or local shell access.

## Define a workflow

Create `hiraku/workflows/greet/workflow.md`:

```markdown
---
id: greet
description: Greet a person.
arguments:
  name: World
---
# Greeting

Hello, {{name}}!
```

Then define a normal LangGraph graph in the sibling `workflow.py`:

```python
from pathlib import Path
from typing import Any, TypedDict

import frontmatter
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, ConfigDict

from hiraku.project import Project
from hiraku.markdown import Markdown, render


class GreetingInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: str = "World"


class State(TypedDict, total=False):
    arguments: dict[str, Any]
    final: str


def input_schema() -> dict[str, Any]:
    """Declare the JSON Schema available before workflow_start."""
    return GreetingInput.model_json_schema()


def build_graph(checkpointer: BaseCheckpointSaver[Any], *, project: Project):
    path = Path(__file__).with_name("workflow.md")
    _, body = frontmatter.parse(path.read_text(encoding="utf-8"))
    prompt = Markdown(body)

    def greet(state: State) -> dict[str, str]:
        arguments = GreetingInput.model_validate(state.get("arguments", {}))
        return {"final": render(prompt, arguments.model_dump())}

    builder = StateGraph(State)
    builder.add_node("greet", greet)
    builder.add_edge(START, "greet")
    builder.add_edge("greet", END)
    return builder.compile(checkpointer=checkpointer)
```

The factory receives the configured checkpoint saver and Hiraku project.
LangGraph owns the state schema, nodes, routing, interrupts, and resume behavior.
Use `interrupt(payload)` for a handoff and `Command(resume=response)` to continue
the same checkpointed thread. Return the final user-facing result in the `final`
state key.

Use standard LangGraph construction directly when a workflow needs branching,
loops, parallel work, or human approval. Hiraku does not add decorators or a
second graph-definition layer. Workflows can call Hiraku's research APIs for
records, launches, tracked runs, and provenance from their nodes.

## Studio monitoring

### Project-scoped context for Python graphs

For graphs that use Studio's persistent ACP sessions, `WorkflowContext` resolves
the registered project, session manager, checkpoint file, and Studio monitor.
Workflow nodes call `workflow.ask()` using a named agent. The helper reuses the
same session across nodes, derives a stable delivery ID from the workflow and
LangGraph task, and associates the turn with the live Studio task.

```python
async with WorkflowContext(
    project_root,
    name="Research review",
    objective=question,
) as workflow:
    workflow.define_agent("designer", agent="codex", title="Designer")
    graph = build_graph(workflow)  # ordinary LangGraph StateGraph
    async for event in workflow.stream(graph, {"question": question}):
        print(event)
```

The project must already be registered in Studio. The context owns its local
Studio database connection when no session factory is supplied, and stores
LangGraph checkpoints in `.hiraku/langgraph-checkpoints.sqlite`. It does not
replace LangGraph's state, routing, interrupt, or resume APIs.

### Declarative Studio workflows

Studio's Workflows page can author and run a limited YAML definition, saved in
`hiraku/workflows/<id>/workflow.yaml`. Definitions declare text inputs, named
ACP harnesses, agent invocation steps, connections, and output references.
Prompt interpolation accepts only `{{ inputs.name }}` and
`{{ steps.step_id.output }}` references. It never evaluates Python or template
expressions. The visual and YAML views use the same validated definition; saved
executions retain a definition snapshot and appear in the existing live graph
inspector.

Open **Studio → Workflows → New workflow** to create a definition, or choose a
saved definition to edit it. The visual editor provides agent invocation steps
and connections; switching to YAML edits the same definition. Use **Validate**
to check it, **Save and validate** to store it in the project, and **Run** to
provide its declared text inputs and start an execution. The workflow must use
an ACP harness available and enabled for the project.

```yaml
version: 1
id: hypothesis-refinement
name: Hypothesis refinement
inputs:
  objective: {type: text, required: true}
agents:
  designer: {agent: codex, title: Designer}
  reviewer: {agent: codex, title: Reviewer}
  methodologist: {agent: codex, title: Methodologist}
steps:
  - id: design
    type: agent.invoke
    agent: designer
    prompt: "Propose a falsifiable hypothesis for {{ inputs.objective }}"
  - id: review
    type: agent.invoke
    agent: reviewer
    prompt: "Review {{ steps.design.output }}"
  - id: methodology
    type: agent.invoke
    agent: methodologist
    prompt: "Assess methods for {{ steps.design.output }}"
  - id: refine
    type: agent.invoke
    agent: designer
    prompt: "Refine {{ steps.design.output }} using {{ steps.review.output }} and {{ steps.methodology.output }}"
connections:
  - {from: design, to: review}
  - {from: design, to: methodology}
  - {from: [review, methodology], to: refine}
outputs:
  refined: "{{ steps.refine.output }}"
```

This compiles to a native LangGraph `StateGraph`; independent reviewer branches
write to a reducer-backed output map and refinement waits on the explicit join.
Studio starts each declarative run in the API process and tracks the task until
that process shuts down. Shutdown cancels its local tasks. It does not supervise
or resume an abandoned graph process after a crash. The ACP runtime still owns
agent sessions and their recovery. Definitions are stored as project YAML; this
change assumes a fresh Studio database for the added nullable execution snapshot
column and does not migrate an existing database.

The YAML editor currently supports agent invocation only. It cannot create a
research record, submit or wait for a job, or collect run metrics. Use a native
Python graph for experiment execution until those deterministic operations are
added as declarative steps.

Python applications can stream a compiled LangGraph through
`hiraku.studio.workflows.Workflows` to persist native task execution and publish
activity to the project's Studio event stream. The graph still runs in the
calling process; this monitor records and displays its execution but does not
detach or recover the graph process.

```python
from hiraku.studio.workflows import Workflows

monitor = Workflows(session_factory)
async for event in monitor.stream(
    project_id=project_id,
    name="Research review",
    objective="Evaluate the candidate hypothesis",
    graph=compiled_graph,
    inputs={"question": question},
):
    print(event)
```

For async streaming with resumable interrupts, compile the graph with an async
checkpointer such as `AsyncSqliteSaver` and provide a stable
`configurable.thread_id`. The example uses a project-local SQLite checkpoint
file. Studio's event database and LangGraph's checkpoint store are separate:
Studio keeps execution metadata and replayable activity, while LangGraph owns
the resumable graph state.

Nodes that use a managed ACP conversation can associate their LangGraph task
with its Studio session and turn. Call `associate_current_task` from inside the
node, before making the turn through `AgentSessions`:

```python
from hiraku.studio.workflows import associate_current_task

async def investigate(state):
    associate_current_task(session_id=state["session_id"], turn_id=state["turn_id"])
    result = await agent_sessions.ask(
        session_id=state["session_id"],
        text=state["question"],
        client_id=state["turn_id"],
    )
    return {"answer": result.response}
```

Studio records the graph topology, inputs, task starts and results, task
associations, final output, and terminal status. The Workflows page replays
project events after refresh and links associated tasks back to their managed
ACP sessions. A stale status means the process stopped reporting; its final
outcome is unknown.

## State and persistence

The workflow session ID maps to LangGraph's `thread_id`; checkpoints are stored in
`.hiraku/langgraph-checkpoints.sqlite` at the project root. The project root's
`.gitignore` should ignore `/.hiraku/`. Use the same workflow session ID for
status and resume.
Checkpoint state is execution state, while Hiraku research records and tracked
runs remain the durable research history.

LangGraph keeps completed threads in its checkpointer. Hiraku does not delete
the checkpoint after completion. Backups and cleanup should be handled at the
project state-directory level.
