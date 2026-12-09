from hiraku.studio.agents.registry import AgentRegistry, AgentStatus


def test_npx_makes_codex_launchable(monkeypatch) -> None:
    monkeypatch.delenv("HIRAKU_STUDIO_CODEX_ACP_COMMAND", raising=False)
    monkeypatch.setattr(
        "hiraku.studio.agents.registry.shutil.which",
        lambda name: "/usr/bin/npx" if name == "npx" else None,
    )

    info = AgentRegistry().inspect("codex")

    assert info.status is AgentStatus.LAUNCHABLE
    assert info.command == ("/usr/bin/npx", "--yes", "@agentclientprotocol/codex-acp")


def test_invalid_command_override_is_unavailable(monkeypatch) -> None:
    monkeypatch.setenv("HIRAKU_STUDIO_CODEX_ACP_COMMAND", '"unterminated')

    info = AgentRegistry().inspect("codex")

    assert info.status is AgentStatus.UNAVAILABLE
    assert info.command is None


def test_agents_are_inspected_without_package_runner(monkeypatch) -> None:
    monkeypatch.delenv("HIRAKU_STUDIO_CODEX_ACP_COMMAND", raising=False)
    monkeypatch.setattr(
        "hiraku.studio.agents.registry.shutil.which", lambda _name: None
    )

    registry = AgentRegistry()
    info = registry.inspect("codex")

    assert info.status is AgentStatus.UNAVAILABLE
    assert registry.inspect("codex") == info
