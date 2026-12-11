# Workflows

Hiraku workflows use LangGraph. You can write them in Python under
`hiraku/workflows/<id>/`, or create a simple agent workflow as YAML in Studio.
Both options use LangGraph to run the workflow.

## Run a workflow

List available graphs and start one:

```bash
hiraku workflow list
hiraku workflow graph count-steps
hiraku workflow start count-steps --arguments-file - <<'JSON'
{"count": 3}
JSON
```

`workflow graph` prints a diagram of the workflow's steps and connections.

The response includes a run ID called `workflow_session_id`. Use it to check
the run without advancing it:

```bash
hiraku workflow status <workflow-session-id>
```

Hiraku saves workflow progress in
`.hiraku/langgraph-checkpoints.sqlite` in the project folder. The checkpoint ID
names the saved point to continue from.

If the workflow pauses and asks for a response, continue it with:

```bash
hiraku workflow resume <workflow-session-id> --checkpoint-id <checkpoint-id> --arguments-file - <<'JSON'
{"token": "...", "decision": "continue"}
JSON
```

Use the `checkpoint_id` shown by start or status. Hiraku rejects an old
checkpoint ID so a response cannot be applied to the wrong pause.

If you use MCP, you can also list, start, check, and resume workflows with MCP
tools. Python workflows can declare their inputs with `input_schema()`. A
workflow that pauses for approval can use the `workflow_approval` tool to ask
for an approve, revise, or stop decision. The workflow should still check the
answer before continuing.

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

## Use agents in a Python workflow

For Python workflows that call coding agents, use `WorkflowContext`. It connects
the graph to the selected project and Studio, and reuses the same agent chat
when multiple steps name the same agent.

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

Add the project to Studio before running this workflow. You can still use
LangGraph's normal Python features, such as branches, loops, and approval steps.

### Declarative Studio workflows

Studio can save simple workflow definitions as YAML in the project. A definition
lists text inputs, named agents, the steps they run, how those steps connect,
and which result to return. You can use an input or an earlier step's result in
a prompt. The editor does not run Python code from YAML.

Open **Studio → Workflows → New workflow** to create a definition, or choose a
saved definition to edit it. The visual editor provides agent invocation steps
and connections; switching to YAML edits the same definition. Use **Validate**
to check it, **Save and validate** to store it in the project, and **Run** to
provide its declared text inputs and start an execution. The workflow must use
an ACP harness available and enabled for the project.

To try the included example, start Studio with `hiraku studio`, select a
registered project, choose **Workflows → New workflow**, switch to **YAML**, and
paste the contents of
[`examples/workflows/hypothesis_refinement.yaml`](../../examples/workflows/hypothesis_refinement.yaml).
Validate and save it, then run it with an objective. The designer writes a
hypothesis, two agents review it at the same time, and the designer uses both
reviews to refine the result. The example uses `codex`; enable that agent for the
project or edit the YAML to use an enabled agent.

The YAML editor currently supports agent steps. It cannot create records, submit
jobs, or collect metrics. Use a Python workflow for end-to-end experiments. A
workflow started from Studio runs in the Studio process and stops when that
process stops; Studio does not restart it after a crash.
