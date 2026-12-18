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

Install and sign in to one of the supported agents before using it: Codex,
Claude Code, Antigravity, or OpenCode. In **Settings → Agents**, enable the
agents you want to use for the selected project. Studio checks the local
commands `codex-acp`, `claude-agent-acp`, `opencode acp`, and `agy acp` without
starting agents. Codex and Claude Code can also be launched through npm or Bun
package runners; those entries are labeled as launchable, and enabling one
confirms that its package may be fetched when a session starts. Their packages
are `@agentclientprotocol/codex-acp` and
`@agentclientprotocol/claude-agent-acp` respectively.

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
Closing Studio's browser tab or switching sessions detaches the AG-UI connection;
the detached session keeper continues the ACP run. If the Studio server itself
restarts while a prompt is running, Hiraku marks it interrupted instead of
sending it again.
For ACP v1 sessions, a cancellation requested for a prompt waiting behind another
turn prevents that waiting prompt from being sent to the agent.

Studio uses AG-UI for all live frontend updates. Chat runs are submitted to the
session AG-UI endpoint and recorded in Hiraku's durable command ledger before
the frontend receives their event stream. The assistant-ui history adapter
loads the transcript from Hiraku's session database and does not write a second
copy. Its `unstable_resume` result tells the runtime to connect to the latest
active command through the AG-UI run stream. Reconnection replays that run's
persisted event journal after the user prompt, so history and live output do not
duplicate the user message. The client sends only the new prompt; it cannot
replace Hiraku's stored transcript.

A separate AG-UI subscription carries session-specific ACP updates and detects
prompts submitted by the CLI, MCP, or workflows. Studio refreshes the session's
server-owned run state and rejoins an active prompt without submitting it
again. Explicit Stop calls Hiraku's prompt cancellation endpoint for the
specific durable run ID. Closing the browser or switching sessions detaches the
stream without cancellation. Workflows and computational jobs keep their
existing Hiraku lifecycles.
Project, workflow, and job notifications are AG-UI `CUSTOM` events; their
original project event names and payloads remain intact in SQLite.

Hiraku projects ACP events onto standard AG-UI message and tool events where
they match the protocol. The persisted ACP event is also available on every
session update as `CUSTOM` event `hiraku.session_event`, preserving native IDs,
permission options, and harness-specific fields for Studio controls.

| Persisted Hiraku event | AG-UI representation |
| --- | --- |
| User prompt | AG-UI `UserMessage` in the run input and durable history snapshot |
| `agent_message_chunk` | `TEXT_MESSAGE_START`, `TEXT_MESSAGE_CONTENT`, `TEXT_MESSAGE_END` |
| `agent_thought_chunk` | `REASONING_MESSAGE_START`, `REASONING_MESSAGE_CONTENT`, `REASONING_MESSAGE_END` |
| `tool_call` | `TOOL_CALL_START` and `TOOL_CALL_ARGS` |
| Nonterminal `tool_call_update` | Lossless `hiraku.session_event` custom event |
| Terminal tool update | `TOOL_CALL_END` and `TOOL_CALL_RESULT`; failure is indicated in event metadata |
| `prompt_complete` / `error` | `RUN_FINISHED` / `RUN_ERROR` |
| `subagent_update` | `SUBAGENT_STARTED` plus the original custom event |
| Permission, elicitation, plans, file changes, usage, attachments, and other ACP updates | Original lossless `hiraku.session_event` custom event |
| Project, workflow, job, and scientific resource notifications | `hiraku.project_event` custom event containing the persisted project event |

ACP remains the backend protocol for the installed agent harnesses. Studio does
not replace their authentication, tools, or execution lifecycle.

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
