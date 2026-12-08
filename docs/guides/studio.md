# Hiraku Studio

Studio uses a Python control plane, a Bun-powered React frontend, and outbound
project runners. Start PostgreSQL, configure `HIRAKU_STUDIO_DATABASE_URL` and
`HIRAKU_STUDIO_SESSION_SECRET`, then run:

```bash
uv run hiraku-studio init-db
uv run hiraku-studio serve
```

In another terminal, run `cd studio && bun install && bun run dev`. Create an
account and project in the UI. Register a runner, then connect its project
checkout with the command shown in Studio. Connect prompts privately for the
runner token, imports existing local records, and skips records already in Studio.
Keep `hiraku-runner` running.

## Leaderboards

Studio reads leaderboard definitions from the connected project's
`hiraku/leaderboards/` directory. Create them with `hiraku leaderboard create`
or edit their YAML directly. The runner syncs definitions and up to 500
normalized runs every 30 seconds, so configured leaderboards appear even before
they have runs. Provider credentials stay in the runner environment: use
`MLFLOW_TRACKING_URI` and the MLflow authentication variables for MLflow, or
`WANDB_API_KEY` for W&B. Install the matching optional Hiraku extra in the
runner environment (`mlflow` or `wandb`).

Studio displays each source in one table with record attribution, parameters,
configured metrics, commit, timestamp, and a link to the source run when
available. A transient tracking-service failure keeps the last successful run
snapshot visible.

Deleting a runner revokes its token and removes it from the active runner list.
Existing jobs and sessions remain in project history. Run `hiraku-studio init-db`
after upgrading to apply schema changes and migrate existing private sessions
into chats.

The runner advertises `acp:codex` and `acp:claude` when `bunx` is available. It
launches the official adapters with Bun on the first session:
`@agentclientprotocol/codex-acp` and
`@agentclientprotocol/claude-agent-acp`. Install the Hiraku `studio` extra in
the runner environment with `uv sync --extra studio` from the Hiraku checkout.
The runner process must have the provider credentials available (`~/.codex` authentication or
`OPENAI_API_KEY`/`CODEX_API_KEY` for Codex; `ANTHROPIC_API_KEY` or
`CLAUDE_CODE_OAUTH_TOKEN` for Claude). Override an adapter command with
`HIRAKU_STUDIO_CODEX_ACP_COMMAND` or `HIRAKU_STUDIO_CLAUDE_ACP_COMMAND`.

Each ACP session runs in its own detached Git worktree under
`.hiraku/studio/worktrees/<session-id>`. Chats and their message history are
private to the owner and persist independently of their primary ACP session.
Native ACP subagents appear in the primary conversation with their own activity
and history. Studio can cancel a native subagent only when the adapter advertises
that capability; it cannot steer one directly. The primary agent can also create
independently managed sessions through Hiraku MCP when work needs another agent,
direct steering, or separate persistence. Codex ACP currently has a
[known limitation](https://github.com/agentclientprotocol/codex-acp/issues/761)
where native subagents may not inherit MCP servers passed when
the parent session starts. Chats can be deleted after all managed agent sessions
finish or are cancelled; deletion removes chat and session history but leaves
worktree files on the runner for inspection or manual integration.
The runner needs network access to download adapter packages the first time.
