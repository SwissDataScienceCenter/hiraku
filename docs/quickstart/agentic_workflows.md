# Agentic workflows

Use a coding agent to explore a research question and guide the next step. For
repeatable procedures, define a LangGraph workflow in Studio or Python.

Use the project from [First experiment](first_experiment.md). It already has a
`binary-classification` task, a threshold baseline, and a `local` leaderboard.

## Connect your coding agent

`hiraku init` installs the Hiraku skill and configures the MCP server for
Claude Code, Codex, and Pi. MCP gives the agent tools to read and create
records, submit jobs, and query runs.

Open the agent in that directory and follow its prompts to trust the project or
enable the server. Ask the agent:

> Use Hiraku's MCP tools to list the project records.

Look for `binary-classification` and its baseline experiment. If the tools are
missing, see [Connect a coding agent](../guides/mcp.md) for client configuration
and PATH setup.

## User-driven development

Set the research question and direct the agent from your coding harness. Ask it
to inspect the project and propose a next step before it edits anything:

> Read the `binary-classification` task and its baseline runs on the `local`
> leaderboard. Propose a test of whether raising the threshold from 0.5 to
> 0.6 preserves accuracy. Wait for my feedback before editing `evaluate.py`.

If you want to proceed, ask the agent to implement the change and record the
experiment:

> Apply the threshold change and show me the diff. When I approve it, commit
> the change and create a child experiment record under `binary-classification`
> with the hypothesis and commit. Submit `uv run python evaluate.py --seed 0`
> for that record. Once the job finishes, compare the tracked result with the
> seed 0 baseline and summarize what you observed.

The agent can use Hiraku's record, job, and run tools directly. Your
conversation sets the pace and provides review points.

## Run a scientific workflow

To define repeatable steps, use **Studio → Workflows** and create a YAML
workflow, or write a native Python LangGraph graph. The workflow guide includes
an example that drafts a hypothesis, runs two reviews in parallel, and refines
the result. Agents in the graph use the same Hiraku MCP tools for scientific
records, jobs, and runs as agents in an ordinary Studio chat.

See [Workflows](../guides/workflows.md) for instructions.
