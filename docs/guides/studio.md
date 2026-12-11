# Hiraku Studio

Hiraku Studio is a local web app for working with research projects. It lets you
browse records, run jobs, chat with coding agents, and view workflow runs.

## Start Studio

For a regular installation, install Hiraku and start Studio:

```bash
uv tool install hiraku
hiraku studio
```

Studio opens in your browser. It runs on your computer and stores its data
locally. You do not need Node.js or Bun to run the installed app.

### Run from a source checkout

To try changes from a checkout, install Python 3.11 or newer, `uv`, and a
[Node.js LTS release](https://nodejs.org/en/download/) (npm is included). From
the repository root, install Python dependencies, build the frontend, and start
Studio:

```bash
uv sync
cd studio
npm install
npm run build
cd ..
uv run hiraku studio
```

The frontend build is ignored by Git, so each person using a checkout builds it
on their own computer. Published Hiraku packages already include the frontend.
Bun is an optional alternative; see `studio/README.md` for the Bun commands.

To edit the frontend with hot reload, start `uv run hiraku studio` in one
terminal. In another terminal, run `npm install` and `npm run dev` from the
`studio/` directory, then open the local address printed by Vite. Vite sends API
requests to Studio on port 8000.

## Open a project

Choose **New project** to open an existing Hiraku project or create one. Select a
project in the sidebar to view its records, jobs, chats, and workflows. Records
stay in the project's `hiraku/records/` folder. Studio keeps chat history on
your computer.

Studio is for local projects and one local user. Keep it on your computer and
do not expose its port to a network.

## Chat with an agent

Install and sign in to an agent before using it. In **Settings → Agents**,
enable the agents you want to use for the selected project. Studio supports
Codex, Claude Code, OpenCode, and Google Antigravity, and can connect to other
compatible agents. If an agent connector is missing, Hiraku can download some
connectors with `npx` (Node.js/npm) or `bunx` (Bun).

Start a chat from **My agent sessions**. If the agent offers model or reasoning
settings, Studio shows those choices before or during the conversation. Agent
requests for permission or additional information appear in the chat for you to
answer.

Each chat works in its own copy of the project under
`.hiraku/studio/worktrees/`. Use **Changes** to review files the agent changed;
they are not copied into your main project folder automatically. The
**Run outputs** view shows files created or changed in that worktree.

Agent sessions and their history remain available after closing the browser.
Studio reconnects to running sessions when it restarts. If an agent prompt was
still running during a restart, Studio marks it interrupted instead of sending
it again.

## Run a workflow

The **Workflows** page shows workflow runs and includes a visual editor for
simple YAML workflows. To try the included hypothesis example:

1. Start Studio with `hiraku studio` and open a registered project.
2. Open **Workflows → New workflow**, then choose **YAML**.
3. Paste the contents of
   [`examples/workflows/hypothesis_refinement.yaml`](../../examples/workflows/hypothesis_refinement.yaml).
4. Validate and save it, then run it with an objective.

The example uses `codex` for its three agents. Enable that agent in the project,
or edit the YAML to use another enabled agent. This workflow drafts and reviews
a hypothesis; it does not run an experiment. The current YAML format supports
agent steps only. See the [workflow guide](workflows.md) for details and native
Python workflows.

Studio runs YAML workflows inside its local API process. Stopping that process
stops its workflows; after a crash, Studio does not restart them automatically.

## Run the Python examples

The examples in `examples/agents/` use the same local sessions shown in Studio.
The project must already be registered, and the chosen agent must be installed,
signed in, and enabled. For example:

```bash
uv run python examples/agents/refine_hypothesis.py /path/to/project
uv run python examples/agents/parallel_sessions.py /path/to/project
```

These examples send real requests to an agent and may use your model account.
For LangGraph workflows, see the [workflow guide](workflows.md).
