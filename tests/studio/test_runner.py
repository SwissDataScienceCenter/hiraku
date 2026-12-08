import subprocess

from hiraku.studio.runner import _agent_command, _session_worktree


def test_agent_commands_use_bunx_and_official_adapters(monkeypatch) -> None:
    monkeypatch.delenv("HIRAKU_STUDIO_CODEX_ACP_COMMAND", raising=False)
    monkeypatch.delenv("HIRAKU_STUDIO_CLAUDE_ACP_COMMAND", raising=False)
    monkeypatch.setattr(
        "hiraku.studio.runner.shutil.which",
        lambda name: "/usr/bin/bunx" if name == "bunx" else None,
    )

    assert _agent_command("codex") == [
        "/usr/bin/bunx",
        "-p",
        "@agentclientprotocol/codex-acp",
        "codex-acp",
    ]
    assert _agent_command("claude") == [
        "/usr/bin/bunx",
        "-p",
        "@agentclientprotocol/claude-agent-acp",
        "claude-agent-acp",
    ]


def test_agent_command_can_be_overridden(monkeypatch) -> None:
    monkeypatch.setenv("HIRAKU_STUDIO_CODEX_ACP_COMMAND", "/opt/codex-acp --stdio")
    assert _agent_command("codex") == ["/opt/codex-acp", "--stdio"]


def test_session_worktree_copies_project_config_and_skills(tmp_path) -> None:
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(tmp_path), "config", "user.email", "test@example.org"],
        check=True,
    )
    subprocess.run(
        ["git", "-C", str(tmp_path), "config", "user.name", "Test"], check=True
    )
    (tmp_path / "hiraku.yml").write_text("storage: studio\nstudio_project_id: demo\n")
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

    assert (worktree / "hiraku.yml").read_text().startswith("storage: studio")
    assert (worktree / ".agents/skills/study/SKILL.md").read_text() == "Research skill"
