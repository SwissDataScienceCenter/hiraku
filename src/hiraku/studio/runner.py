"""Outbound runner for Hiraku Studio jobs and ACP agent sessions."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import shlex
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

import click

logger = logging.getLogger(__name__)


def _agent_command(agent: str) -> list[str] | None:
    override = os.environ.get(f"HIRAKU_STUDIO_{agent.upper()}_ACP_COMMAND")
    if override:
        return shlex.split(override)
    bunx = shutil.which("bunx")
    if not bunx:
        return None
    package, executable = {
        "codex": ("@agentclientprotocol/codex-acp", "codex-acp"),
        "claude": ("@agentclientprotocol/claude-agent-acp", "claude-agent-acp"),
    }[agent]
    return [bunx, "-p", package, executable]


class RunnerClient:
    """Small stdlib HTTP client for the runner protocol."""

    def __init__(self, url: str, token: str, *, timeout: float = 20) -> None:
        self.url = url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def request(
        self, path: str, body: dict | None = None, *, method: str = "POST"
    ) -> dict | list | None:
        payload = None if body is None else json.dumps(body).encode()
        request = Request(
            f"{self.url}{path}",
            data=payload,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
            },
            method=method,
        )
        with urlopen(request, timeout=self.timeout) as response:
            data = response.read()
            return json.loads(data) if data else None


def _capabilities() -> list[str]:
    from psij import JobExecutor

    available = ["local-detached"]
    for name in ("slurm", "renku", "ssh"):
        try:
            JobExecutor.get_instance(name)
        except (ImportError, ValueError, KeyError):
            continue
        available.append(name)
    available.extend(
        f"acp:{agent}" for agent in ("codex", "claude") if _agent_command(agent)
    )
    return available


def _session_worktree(root: Path, session_id: str) -> Path:
    worktree = root / ".hiraku" / "studio" / "worktrees" / session_id
    worktree.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "-C", str(root), "worktree", "add", "--detach", str(worktree), "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    )
    shutil.copy2(root / "hiraku.yml", worktree / "hiraku.yml")
    for skills in (".agents/skills", ".claude/skills"):
        source = root / skills
        if source.is_dir():
            shutil.copytree(source, worktree / skills, dirs_exist_ok=True)
    return worktree


def _run_agent_session(client: RunnerClient, root: Path, task: dict) -> None:
    session_id = task["id"]
    command = _agent_command(task["agent"])
    worktree: Path | None = None
    if command is None:
        client.request(
            f"/api/v1/runner/sessions/{session_id}/result",
            {"status": "failed"},
        )
        client.request(
            f"/api/v1/runner/sessions/{session_id}/events",
            {
                "kind": "error",
                "payload": {"message": "Install Bun to launch ACP agents."},
            },
        )
        return
    try:
        worktree = _session_worktree(root, session_id)
        asyncio.run(_run_acp(client, command, worktree, session_id))
    except Exception as exc:
        message = (
            "ACP support is missing from this Python environment; run "
            "`uv sync --extra studio` in the Hiraku checkout and restart the runner."
            if isinstance(exc, ModuleNotFoundError) and exc.name == "acp"
            else str(exc)
        )
        client.request(
            f"/api/v1/runner/sessions/{session_id}/result",
            {"status": "failed", "worktree_path": str(worktree) if worktree else None},
        )
        client.request(
            f"/api/v1/runner/sessions/{session_id}/events",
            {"kind": "error", "payload": {"message": message}},
        )


async def _run_acp(
    client: RunnerClient, command: list[str], worktree: Path, studio_session_id: str
) -> None:
    from acp import PROTOCOL_VERSION, Client, spawn_agent_process
    from acp.schema import (
        AllowedOutcome,
        ClientCapabilities,
        DeniedOutcome,
        EnvVariable,
        McpServerStdio,
        SubagentCapabilities,
        TextContentBlock,
    )

    pending: dict[str, asyncio.Future[str]] = {}
    update_lock = asyncio.Lock()
    active_reply: list[str] = []
    root_session_id: str | None = None
    active_prompt_id: str | None = None

    class StudioACPClient(Client):
        async def session_update(
            self, session_id: str, update: object, **kwargs
        ) -> None:
            if getattr(update, "session_update", None) == "agent_message_chunk":
                content = getattr(update, "content", None)
                if session_id == root_session_id:
                    active_reply.append(getattr(content, "text", ""))
            payload = update.model_dump(mode="json", by_alias=True)
            payload["acp_session_id"] = session_id
            if active_prompt_id:
                payload["client_id"] = active_prompt_id
            async with update_lock:
                await asyncio.to_thread(
                    client.request,
                    f"/api/v1/runner/sessions/{studio_session_id}/events",
                    {
                        "kind": getattr(update, "session_update", "update"),
                        "payload": payload,
                    },
                )

        async def auth_status_update(self, state: str, **kwargs) -> None:
            await asyncio.to_thread(
                client.request,
                f"/api/v1/runner/sessions/{studio_session_id}/events",
                {"kind": "auth_status", "payload": {"state": state}},
            )

        async def request_permission(
            self, session_id: str, tool_call: object, options: list, **kwargs
        ):
            permission_id = str(uuid4())
            future: asyncio.Future[str] = asyncio.get_running_loop().create_future()
            pending[permission_id] = future
            await asyncio.to_thread(
                client.request,
                f"/api/v1/runner/sessions/{studio_session_id}/events",
                {
                    "kind": "permission_request",
                    "payload": {
                        "permission_id": permission_id,
                        "acp_session_id": session_id,
                        "tool_call": tool_call.model_dump(mode="json", by_alias=True),
                        "options": [
                            option.model_dump(mode="json", by_alias=True)
                            for option in options
                        ],
                    },
                },
            )
            decision = await future
            pending.pop(permission_id, None)
            allowed = next(
                (option for option in options if option.kind.startswith("allow")),
                options[0],
            )
            from acp.schema import RequestPermissionResponse

            return RequestPermissionResponse(
                outcome=(
                    AllowedOutcome(option_id=allowed.option_id)
                    if decision == "allow"
                    else DeniedOutcome()
                )
            )

    agent_client = StudioACPClient()
    uv = sys.executable
    mcp = McpServerStdio(
        name="hiraku",
        command=uv,
        args=["-m", "hiraku.cli", "mcp", "serve"],
        env=[
            EnvVariable(
                name="HIRAKU_STUDIO_RUNNER_TOKEN",
                value=os.environ["HIRAKU_STUDIO_RUNNER_TOKEN"],
            ),
            EnvVariable(name="HIRAKU_STUDIO_API_URL", value=client.url),
            EnvVariable(name="HIRAKU_STUDIO_SESSION_ID", value=studio_session_id),
        ],
    )
    inbox_path = f"/api/v1/runner/sessions/{studio_session_id}/inbox"
    agent_env = {
        key: os.environ[key]
        for key in (
            "ANTHROPIC_API_KEY",
            "CLAUDE_CODE_OAUTH_TOKEN",
            "CODEX_API_KEY",
            "OPENAI_API_KEY",
        )
        if key in os.environ
    }
    async with spawn_agent_process(
        agent_client,
        *command,
        cwd=worktree,
        env=agent_env,
        use_unstable_protocol=True,
    ) as (
        conn,
        process,
    ):
        initialized = await conn.initialize(
            protocol_version=PROTOCOL_VERSION,
            client_capabilities=ClientCapabilities(subagents=SubagentCapabilities()),
        )
        capabilities = initialized.agent_capabilities
        response = await conn.new_session(cwd=str(worktree), mcp_servers=[mcp])
        native_id = response.session_id
        root_session_id = native_id
        await asyncio.to_thread(
            client.request,
            f"/api/v1/runner/sessions/{studio_session_id}/result",
            {
                "status": "active",
                "native_session_id": native_id,
                "worktree_path": str(worktree),
            },
        )
        after = 0
        prompt_tasks: set[asyncio.Task] = set()
        prompt_lock = asyncio.Lock()
        cancelled = False

        async def run_prompt(text: str, client_id: str | None) -> None:
            nonlocal active_prompt_id
            async with prompt_lock:
                active_reply.clear()
                active_prompt_id = client_id
                try:
                    response = await conn.prompt(
                        native_id, [TextContentBlock(text=text)]
                    )
                except Exception as exc:
                    kind = "error"
                    payload = {"message": str(exc), "client_id": client_id}
                    if client_id:
                        with contextlib.suppress(Exception):
                            await asyncio.to_thread(
                                client.request,
                                f"/api/v1/runner/sessions/{studio_session_id}/chat-message",
                                {"content": f"Error: {exc}"},
                            )
                else:
                    kind = "prompt_complete"
                    payload = {
                        "stop_reason": response.stop_reason,
                        "client_id": client_id,
                    }
                    if active_reply:
                        await asyncio.to_thread(
                            client.request,
                            f"/api/v1/runner/sessions/{studio_session_id}/chat-message",
                            {"content": "".join(active_reply)},
                        )
                finally:
                    active_prompt_id = None
                await asyncio.to_thread(
                    client.request,
                    f"/api/v1/runner/sessions/{studio_session_id}/events",
                    {"kind": kind, "payload": payload},
                )

        while process.returncode is None:
            events = (
                await asyncio.to_thread(
                    client.request, f"{inbox_path}?after={after}", method="GET"
                )
                or []
            )
            for event in events:
                after = max(after, event["id"])
                payload = event["payload"]
                if event["kind"] == "prompt":
                    task = asyncio.create_task(
                        run_prompt(payload["text"], payload.get("client_id"))
                    )
                    prompt_tasks.add(task)
                    task.add_done_callback(prompt_tasks.discard)
                elif event["kind"] == "cancel":
                    await conn.cancel(native_id)
                    if (
                        capabilities.session_capabilities
                        and capabilities.session_capabilities.close
                    ):
                        with contextlib.suppress(Exception):
                            await conn.close_session(native_id)
                    process.terminate()
                    cancelled = True
                    for task in prompt_tasks:
                        task.cancel()
                    break
                elif event["kind"] == "native_child_cancel":
                    await conn.cancel(payload["acp_session_id"])
                elif event["kind"] == "permission_response":
                    future = pending.get(payload["permission_id"])
                    if future and not future.done():
                        future.set_result(payload["decision"])
            if cancelled:
                break
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(process.wait(), timeout=0.5)
        await asyncio.gather(*prompt_tasks, return_exceptions=True)
        if (
            not cancelled
            and capabilities.session_capabilities
            and capabilities.session_capabilities.close
        ):
            with contextlib.suppress(Exception):
                await conn.close_session(native_id)
        final_status = (
            "cancelled"
            if cancelled
            else "completed"
            if process.returncode == 0
            else "failed"
        )
        await asyncio.to_thread(
            client.request,
            f"/api/v1/runner/sessions/{studio_session_id}/result",
            {
                "status": final_status,
                "native_session_id": native_id,
                "worktree_path": str(worktree),
            },
        )
        if final_status == "failed":
            await asyncio.to_thread(
                client.request,
                f"/api/v1/runner/sessions/{studio_session_id}/events",
                {
                    "kind": "error",
                    "payload": {
                        "message": f"ACP agent exited with code {process.returncode}"
                    },
                },
            )


def _execute_job(task: dict, root: Path) -> dict:
    from filelock import FileLock

    from ..io import atomic_write
    from ..job import prepare_job, submit_job
    from ..project import Project

    project = Project.discover(root)
    spool = project.hiraku_dir / "studio" / "tasks" / f"{task['id']}.json"
    spool.parent.mkdir(parents=True, exist_ok=True)
    lock_path = spool.with_suffix(".lock")
    with FileLock(str(lock_path)):
        if spool.exists():
            previous = json.loads(spool.read_text(encoding="utf-8"))
            if previous.get("state") == "submitted":
                return previous["result"]
            return {
                "state": "FAILED",
                "error": (
                    "Runner restarted while submitting; inspect local job history "
                    "before retrying."
                ),
            }
        atomic_write(spool, json.dumps({"state": "submitting"}))
        payload = task["payload"]
        job = prepare_job(
            payload["command"],
            project=project,
            record_id=payload.get("record_id"),
            directory=Path(payload["directory"]) if payload.get("directory") else root,
        )
        try:
            submission = submit_job(job, project=project, executor=payload["executor"])
        except Exception as exc:
            result = {"state": "FAILED", "error": str(exc)}
        else:
            result = {
                "state": submission.status.state,
                "hiraku_job_id": submission.id,
                "native_id": submission.native_id,
                "executor": submission.executor,
                "status": submission.status.model_dump(mode="json"),
                "logs": submission.logs(project),
            }
        atomic_write(
            spool, json.dumps({"state": "submitted", "result": result}, default=str)
        )
        return result


def _sync_active_jobs(client: RunnerClient, root: Path) -> None:
    from ..job import Submission
    from ..project import Project

    project = Project.discover(root)
    jobs = client.request("/api/v1/runner/jobs/active", method="GET") or []
    for job in jobs:
        result = job.get("result") or {}
        local_id = result.get("hiraku_job_id")
        if not local_id:
            continue
        try:
            submission = Submission.load(project, local_id)
            submission.refresh(project)
            result = {
                **result,
                "status": submission.status.model_dump(mode="json"),
                "logs": submission.logs(project),
            }
            client.request(
                f"/api/v1/runner/jobs/{job['id']}/result",
                {"state": submission.status.state, "result": result},
            )
        except (OSError, ValueError, KeyError):
            continue


def _sync_leaderboards(client: RunnerClient, root: Path) -> None:
    from ..project import Project
    from ..tracking import Leaderboard

    project = Project.discover(root)
    names = Leaderboard.list(project)
    if not names:
        logger.info("No leaderboard definitions found in the runner project")
    items = []
    for name in names:
        try:
            leaderboard = Leaderboard.load(project, name)
        except Exception as exc:
            logger.warning(
                "Cannot load leaderboard %s (%s); keeping its previous snapshot",
                name,
                type(exc).__name__,
            )
            continue
        item = {
            "name": name,
            "source_type": leaderboard.source.type,
            "metrics": [
                metric.model_dump(mode="json") for metric in leaderboard.metrics
            ]
            if leaderboard.metrics is not None
            else None,
            "runs": None,
        }
        try:
            runs = leaderboard.list_runs(project, limit=500)
            item["runs"] = [run.model_dump(mode="json") for run in runs]
        except Exception as exc:
            logger.warning(
                "Cannot read runs for leaderboard %s (%s); "
                "keeping its previous snapshot",
                name,
                type(exc).__name__,
            )
        items.append(item)
    try:
        client.request(
            "/api/v1/runner/leaderboards/sync-all", {"names": names, "items": items}
        )
    except HTTPError as exc:
        logger.warning("Leaderboard sync failed with Studio HTTP %s", exc.code)
    except (URLError, TimeoutError, OSError) as exc:
        logger.warning("Leaderboard sync failed (%s)", type(exc).__name__)


def run_runner(client: RunnerClient, root: Path, interval: float = 3) -> None:
    """Poll forever, execute queued tasks, and report their first status."""
    root = root.expanduser().resolve()
    last_sync = 0.0
    while True:
        try:
            client.request(
                "/api/v1/runner/heartbeat", {"capabilities": _capabilities()}
            )
            _sync_active_jobs(client, root)
            if time.monotonic() - last_sync >= 30:
                _sync_leaderboards(client, root)
                last_sync = time.monotonic()
            task = client.request("/api/v1/runner/tasks/claim", {})
            if task and task.get("kind") == "job":
                try:
                    result = _execute_job(task, root)
                except Exception as exc:
                    result = {"state": "FAILED", "error": str(exc)}
                client.request(
                    f"/api/v1/runner/jobs/{task['id']}/result",
                    {"state": result.pop("state", "FAILED"), "result": result},
                )
            elif task and task.get("kind") == "agent_session":
                threading.Thread(
                    target=_run_agent_session,
                    args=(client, root, task),
                    name=f"hiraku-acp-{task['id']}",
                    daemon=True,
                ).start()
        except (HTTPError, URLError, TimeoutError, OSError):
            pass
        time.sleep(interval)


@click.command()
@click.option("--url", required=True, help="Studio API base URL.")
@click.option(
    "--token", envvar="HIRAKU_STUDIO_RUNNER_TOKEN", required=True, hide_input=True
)
@click.option(
    "--project", "root", type=click.Path(path_type=Path, exists=True), required=True
)
@click.option(
    "--interval", type=click.FloatRange(min=0.2), default=3, show_default=True
)
def main(url: str, token: str, root: Path, interval: float) -> None:
    """Connect an existing Hiraku project to Studio."""
    run_runner(RunnerClient(url, token), root, interval)
