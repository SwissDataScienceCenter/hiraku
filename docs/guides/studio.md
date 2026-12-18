# Hiraku Studio

Hiraku Studio is a local web app for working with research projects. It lets you
browse records, monitor jobs, chat with coding agents, and view workflow runs. The
project navigation provides Overview, Records, Jobs, Workflows, Leaderboards,
Chats; recent agent sessions remain available in the sidebar.

## Start Studio

Install Hiraku with the `studio` extra, then start Studio:

```bash
uv tool install 'hiraku[studio]'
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
uv sync --extra studio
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

Choose **New project** to open an existing Hiraku project or create one. Use the
project switcher in the top bar to move between projects. The sidebar links to
records, jobs, chats, workflows, leaderboards, and settings.
Studio is read-only for computational jobs; submit them with the Hiraku CLI or
MCP interface. Records stay in the project's `hiraku/records/` folder. Studio
keeps chat history on your computer.

Studio is for local projects and one local user. Keep it on your computer and
do not expose its port to a network.

## Chat with an agent

Install and sign in to an agent before using it. In **Settings → Agents**,
enable the agents you want to use for the selected project. Studio discovers
the local commands `codex-acp`, `claude-agent-acp`, `opencode acp`, and
`agy acp`; custom commands can be configured with
`HIRAKU_STUDIO_<NAME>_ACP_COMMAND`. Discovery checks executables without
starting agents or installing packages. Some harnesses can instead be launched
through npm or Bun package runners. Those entries are labeled as launchable;
enabling one confirms that its package may be fetched when a session starts.
For example, the official Codex adapter supports `npx -y
@agentclientprotocol/codex-acp`, and Claude's adapter supports `npx
@agentclientprotocol/claude-agent-acp`. OpenCode documents `opencode acp`, and
Google Antigravity documents `agy acp`.

Use **Refresh** in Agent settings after installing a harness or changing its
custom command. A newly opened chat selects an available enabled harness. It
does not initialize an agent until you choose **Prepare agent**; ACP then
provides the model and reasoning options before you send the first prompt.

Start a chat from **Chats** or **New session** in the sidebar. If the agent offers
model or reasoning settings, Studio shows those choices before or during the
conversation. Agent requests for permission or additional information appear in
the chat for you to answer.
Consecutive reasoning and tool calls appear together in collapsible activity
sections; the agent's response remains in the conversation.

Each chat works in its own copy of the project under
`.hiraku/studio/worktrees/`. Use **Changes** to review files the agent changed;
they are not copied into your main project folder automatically. The
**Run outputs** view shows files created or changed in that worktree.
The Files tab refreshes an open file preview while you inspect it.

Agent sessions and their history remain available after closing the browser.
Studio reconnects to running sessions when it restarts. If an agent prompt was
still running during a restart, Studio marks it interrupted instead of sending
it again.
For ACP v1 sessions, a cancellation requested for a prompt waiting behind another
turn prevents that waiting prompt from being sent to the agent.

ACP v1 is the default. ACP v2 remains experimental: notification deduplication
and compatibility with the Studio conversation frontend need further work before
v2 sessions can be considered reliable.

Studio starts agents in detached worktrees and supplies the Hiraku MCP server.
Relative tracking paths resolve inside that worktree; local data that is not in
the worktree is not automatically copied there. Availability of MCP tools and
skills also depends on the selected agent and its ACP implementation.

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
