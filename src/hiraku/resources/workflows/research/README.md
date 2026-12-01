# LangGraph research workflowexample

This example runs a parallel research workflow in a Hiraku project. It drafts research hypotheses, asks for approval, runs experiments, and summarizes the results.

The workflow uses the project’s Hiraku records, execution backend, and tracking configuration.

## Set up

From the root of the Hiraku project where you want to run the workflow, copy the example files:

```bash
cp path/to/hiraku/examples/langgraph/.env.example .env
cp path/to/hiraku/examples/langgraph/langgraph.json langgraph.json
cp path/to/hiraku/examples/langgraph/research.py research.py
```

Replace `path/to/hiraku` with the path to this Hiraku checkout.
Edit `.env` and set the model name, OpenAI-compatible endpoint, and API key.

## Run (LangSmith Studio)

From the project root, start the LangGraph development server:

```bash
uv run langgraph dev
```

## Graph

![alt text](image.png)

The graph takes three inputs:

- `parent_record_id`: ID of the Hiraku record that provides project context and receives the final synthesis.
- `objective`: the research question for the campaign.
- `budget`: experiments per hypothesis, from 1 to 10.

For example, start with an existing record ID and your research question:

```json
{
  "parent_record_id": "research/my-project",
  "objective": "Can the proposed method improve model accuracy?",
  "budget": 2
}
```

The planner proposes testable hypotheses, then the graph pauses at its only human interrupt.

The plan can be approved, revised, or rejected. A revision returns to planning while approval starts one researcher per hypothesis in parallel.

Each researcher creates an isolated Git worktree, investigates the project, implements and runs experiments, and records results.

It repeats up to the requested budget. When all researchers finish, the graph writes a synthesis to the parent record.