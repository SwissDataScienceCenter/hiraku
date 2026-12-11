# Hiraku Studio

Hiraku Studio is a personal research environment. Its React/Vite frontend talks
to a local FastAPI API, which opens Hiraku projects on your computer and runs
jobs and agent sessions with your local credentials.

Install Hiraku once, then start Studio from any directory:

```bash
uv tool install hiraku
hiraku studio
```

The command starts the local API, serves the bundled frontend, and opens Studio
in your browser. The frontend assets ship inside Hiraku, so running the
installed Studio does not require Node.js or Bun.

To work on the Studio frontend, install Node.js (which includes npm) and use
the commands in `studio/README.md`. Bun is an optional alternative. Node.js/npm
are also needed if you choose to launch an ACP adapter through `npx`; adapters
installed directly or launched with `bunx` have their own requirements.

Studio is a localhost-only, single-user application. The API accepts loopback
Host headers and rejects cross-origin state changes to reduce DNS rebinding and
browser CSRF risks. Do not expose the API port to a network or treat localhost
as an authentication boundary; local processes and browser extensions remain
within the trust boundary.

Studio opens with your previously configured projects in the sidebar. Use
**New project** to open an existing Hiraku folder or initialize a new folder.
Enter a project name and location; relative locations resolve from the
directory where Studio was started. Missing folders are initialized with
Hiraku's project structure.
Select a project to open its overview; project pages use stable URLs such as
`/projects/<project-id>/records` and `/projects/<project-id>/chats`. You can
switch projects in the sidebar and start conversations in the selected project.
Records stay in the project's `hiraku/records/` directory. Sessions and their
messages are stored in `~/.local/share/hiraku/studio.sqlite`. Chat is a UI term;
the API and database store a single AgentSession resource. The database location
can be changed in Studio preferences.

Studio now uses a simplified SQLite schema. Existing databases from an earlier
Studio version are not migrated or overwritten automatically. To reset a local
development database, stop Studio and all detached ACP keepers first, then move
`~/.local/share/hiraku/studio.sqlite` to a backup name. Start Studio to create a
fresh database and register the projects again. This reset does not remove
project files or session worktrees. Keep the backup if you need data from the old
schema; it is not readable by the current Studio implementation. For example:

```bash
cp ~/.local/share/hiraku/studio.sqlite ~/.local/share/hiraku/studio.sqlite.backup
mv ~/.local/share/hiraku/studio.sqlite ~/.local/share/hiraku/studio.sqlite.old
hiraku studio
```

If Studio uses a custom data directory, back up and move that directory's
`studio.sqlite` instead. An incompatible database now raises an actionable error
and is left untouched.

The Studio API starts local agent sessions for opened projects. It discovers
supported PSI/J executors and resolves the supported ACP agents: Codex, Claude
Code, OpenCode, and Google Antigravity (`agy acp`). Hiraku does not install
agents automatically. Agent settings and model choices come from ACP after the
agent session initializes.
Register another ACP command with `HIRAKU_STUDIO_<NAME>_ACP_COMMAND`, for
example `HIRAKU_STUDIO_GEMINI_ACP_COMMAND="gemini --acp"`; it must speak ACP
over stdio. Known agents are resolved even when custom-agent autodiscovery is
disabled. Codex and Claude Code are launchable through `bunx` or `npx` when
their adapters are missing; enabling a launchable agent in **Settings → Agents**
confirms that Hiraku may download and run its adapter when a session starts.
Using the `npx` launch path requires Node.js/npm; the `bunx` path requires Bun.
OpenCode is selected by default when available. Each chat runs in a Git worktree under
`.hiraku/studio/worktrees/` in the project.
Use **Settings → Agents** to show environment-configured custom agents and
control which agents appear in the new-chat selector. Agent choices are stored
per project. Model, mode, and reasoning choices appear only when the selected
ACP agent advertises those configuration options.
ACP initialization and session creation or restoration have a combined 60-second
deadline. Failures include the last 8 KiB of agent stderr in the session error;
the new-chat screen waits up to 90 seconds for initialization events.
Detached ACP keeper processes own agent subprocesses and write events directly
to the shared SQLite database. Browser disconnection does not affect a session;
after an API restart Studio reconnects to active keepers or restores the native
ACP session; a prompt that was in flight is marked interrupted rather than
sent twice.

In **My agent sessions**, start a chat with an available ACP agent. The chat
start screen initializes the selected agent and lets you choose an advertised
model before sending the first prompt. The chat composer shows model and
reasoning controls when that agent advertises them; changes apply to the active
session.
The model picker uses the same agent rail and model list on both screens.
During creation the rail selects an agent; in an existing session it shows the
session's current agent.
Session views include a worktree file browser, a **Changes** list with
read-only diffs, and a separate **Run outputs** list. Changes include agent
commits and untracked files relative to the worktree's common base; viewing them
does not pause the agent or apply changes to the project checkout. Run outputs
includes supported files changed in that session's worktree (PNG, JPEG, GIF,
WebP, CSV, TSV, JSON, and Markdown), excluding record paths. Images, tables, and
Markdown files can be previewed or downloaded in the chat.

### Workflows

The **Workflows** page lists live and historical LangGraph executions and
supports authoring constrained YAML definitions with a visual graph editor.
Definitions are saved in the selected project's `hiraku/workflows/` directory
and compiled to native LangGraph graphs. The current definition format runs ACP
agent steps; it does not submit research jobs or collect run metrics. See the
[workflow guide](workflows.md) for the schema and an example.

Studio starts a YAML workflow inside its local API process. Shutting down that
process cancels the run; after an abrupt process crash it is not automatically
restarted or resumed. Its checkpoint and execution history may remain available
for inspection.

### Managed ACP runtime

LangGraph nodes, Studio, and Python applications use `AgentSessions` as the
single Hiraku interface for managed ACP execution. It creates persistent
conversation rows, records idempotent prompt commands, waits for stored turn
results, and exposes inspection, cancellation, and recovery. It does not create
an ephemeral ACP execution mode; callers that need one can use the official ACP
SDK directly.

The runtime components have separate responsibilities:

- `AgentSessions` owns the async application API and maps create, prompt, wait,
  inspection, cancellation, and recovery requests onto persisted session data.
- `AgentManager` claims queued sessions, resolves their launch command, starts a
  keeper, and reconciles keepers and queued sessions during startup.
- `AgentStore` owns database operations shared with the keeper: command claim
  and completion, runtime state, session transitions, messages, and callback
  event writes.
- The detached keeper owns the ACP connection and agent process for one
  conversation. It polls durable commands, maintains the isolated Git worktree,
  and records outcomes. It can outlive the Studio API and browser connection.
- The ACP client callbacks translate protocol updates, permission requests,
  auth status, and elicitation into durable events. Permission and elicitation
  callbacks wait for a Studio response before returning the native ACP result.
- `SessionCommand` is the durable API-to-keeper inbox. `SessionEvent` is the
  ordered conversation event log used by the API and reconnectable SSE stream.
  Both are required by the detached process boundary; the ACP SDK supplies the
  protocol connection and callbacks, not these persistence guarantees.

The public AgentSessions API intentionally delegates persistence to AgentStore
where the keeper and API need the same operation. Some route handlers still
query and update session rows directly for HTTP-specific validation and
responses; changes to command claims, keeper state, or lifecycle transitions
belong in the runtime/store path so those transitions remain consistent.

Python applications can use the same durable execution interface without
calling HTTP routes. Construct `AgentSessions` with an `AgentManager`, then use
its async `create`, `submit`, `wait_for_turn`, `ask`, `inspect`, `cancel`, and
`recover` methods. Turn waits read stored results and leave Studio's event stream
available to the UI.

```python
from hiraku.studio.agents.manager import AgentManager
from hiraku.studio.agents.runtime import AgentSessions

sessions = AgentSessions(AgentManager(session_factory, database_path))
session = await sessions.create(
    project_id=project_id,
    agent="codex",
    title="Investigate hypothesis",
    idempotency_key=operation_id,
)
result = await sessions.ask(
    session_id=session.id,
    text="Design a reproducible experiment.",
    client_id=turn_id,
)
```

### Programmatic research examples

The standalone examples under `examples/agents/` use Studio's SQLite database
and require the target project to be registered in Studio. Install and
authenticate the chosen ACP harness first, then enable it in project agent
settings. OpenCode is the default harness:

```bash
uv run python examples/agents/refine_hypothesis.py /path/to/project
uv run python examples/agents/parallel_sessions.py /path/to/project
```

Pass `--agent codex` or `--reviewer-agent claude` to select other installed
harnesses. Both examples print the created Studio session IDs. Their sessions
remain persisted and visible in Studio after the Python process exits. Supply a
stable `--operation-id` when retrying after a client-side failure; session and
turn delivery IDs are derived from that value.

The refinement example asks a designer to propose a hypothesis from project
records, asks an independent reviewer to critique it, and asks the designer to
refine the proposal. `parallel_sessions.py` uses `asyncio.gather` for separate
questions. Each task owns its ACP conversation and Git worktree while all tasks
use the same project records, tracking tools, and Studio database.

The optional real-harness smoke check requires an installed, authenticated
OpenCode executable and may incur model usage. It is separate from the
deterministic mock-agent tests; the standard test suite does not contact model
providers. Run it with:

```bash
uv run python examples/agents/smoke_opencode.py /path/to/project
```

It verifies native config discovery, streamed and persisted response content,
turn completion, then cancels the temporary session.

Leaderboards are read from `hiraku/leaderboards/`. Provider credentials and
optional packages remain in the local API environment (`MLFLOW_TRACKING_URI`,
MLflow authentication variables, or `WANDB_API_KEY`).

Studio currently works with local projects only. Shared projects, user
accounts, invitations, and remote agent connections are not available.
