import subprocess

import pytest

import hiraku.studio.agents.session as runner
from hiraku.studio.agents.session import (
    _session_worktree,
)


@pytest.mark.parametrize("stage", ["initialize", "session/new", "session/load"])
def test_acp_setup_timeout_reports_stderr_and_stops_process(
    tmp_path, monkeypatch, stage
) -> None:
    import asyncio
    import sys

    monkeypatch.setattr(runner, "_ACP_SETUP_TIMEOUT", 0.5)
    monkeypatch.setenv("HIRAKU_STUDIO_DATABASE", str(tmp_path / "studio.sqlite"))
    script = tmp_path / "agent.py"
    script.write_text(
        "import json, sys, time\n"
        "sys.stderr.write('startup diagnostic\\n')\n"
        "sys.stderr.flush()\n"
        "for line in sys.stdin:\n"
        " request = json.loads(line)\n"
        f" if request.get('method') == {stage!r}: time.sleep(30)\n"
        " if request.get('method') == 'initialize':\n"
        "  print(json.dumps({'jsonrpc': '2.0', 'id': request['id'], "
        "'result': {'protocolVersion': 1, 'agentCapabilities': "
        "{'loadSession': True}}}), flush=True)\n"
    )
    state = {"native_session_id": "saved"} if stage == "session/load" else {}

    class Store:
        def event(self, *args, **kwargs):
            pass

    async def check():
        async with asyncio.timeout(10):
            with pytest.raises(RuntimeError, match="ACP setup did not finish") as error:
                await runner._run_acp(
                    Store(),
                    [sys.executable, str(script)],
                    tmp_path,
                    "session",
                    state,
                    tmp_path / "owner.json",
                )
            assert "startup diagnostic" in str(error.value)

    asyncio.run(check())


def test_acp_process_drains_large_stderr_and_reports_exit(tmp_path) -> None:
    import asyncio
    import sys

    from acp import PROTOCOL_VERSION, Client

    class Probe(Client):
        pass

    async def check():
        async with asyncio.timeout(10):
            with pytest.raises(RuntimeError, match="final diagnostic") as error:
                async with runner._agent_process(
                    Probe(),
                    [
                        sys.executable,
                        "-c",
                        "import sys; sys.stderr.write('x' * 300000 + "
                        "'final diagnostic'); sys.stderr.flush()",
                    ],
                    tmp_path,
                    {},
                ) as (conn, process):
                    await conn.initialize(protocol_version=PROTOCOL_VERSION)
            assert len(str(error.value)) < 8500
            assert process.returncode is not None

    asyncio.run(check())


def test_session_worktree_copies_project_config_and_skills(tmp_path) -> None:
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(tmp_path), "config", "user.email", "test@example.org"],
        check=True,
    )
    subprocess.run(
        ["git", "-C", str(tmp_path), "config", "user.name", "Test"], check=True
    )
    (tmp_path / "hiraku.yml").write_text("hiraku_dir: hiraku\n")
    skill = tmp_path / ".agents" / "skills" / "study" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("Research skill")
    subprocess.run(["git", "-C", str(tmp_path), "add", "hiraku.yml"], check=True)
    subprocess.run(
        ["git", "-C", str(tmp_path), "commit", "-m", "init"],
        check=True,
        capture_output=True,
    )

    worktree = _session_worktree(tmp_path, "session-1")

    assert (worktree / "hiraku.yml").read_text().startswith("hiraku_dir: hiraku")
    assert (worktree / ".agents/skills/study/SKILL.md").read_text() == "Research skill"


def test_studio_data_dir_migrates_legacy_database_once(tmp_path, monkeypatch) -> None:
    import sqlite3
    from pathlib import Path

    from hiraku.studio.storage import migrate_legacy_database, studio_data_dir

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    legacy = tmp_path / ".hiraku/studio/studio.sqlite"
    legacy.parent.mkdir(parents=True)
    with sqlite3.connect(legacy) as database:
        database.execute("CREATE TABLE marker (value TEXT)")
        database.execute("INSERT INTO marker VALUES ('preserved')")

    destination = studio_data_dir() / "studio.sqlite"
    migrate_legacy_database(destination)

    with sqlite3.connect(destination) as database:
        assert database.execute("SELECT value FROM marker").fetchone() == ("preserved",)
    assert legacy.exists()
