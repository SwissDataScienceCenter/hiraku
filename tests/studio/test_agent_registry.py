from hiraku.agents.registry import AgentRegistry, AgentStatus


def test_npx_makes_codex_launchable(monkeypatch) -> None:
    monkeypatch.delenv("HIRAKU_STUDIO_CODEX_ACP_COMMAND", raising=False)
    monkeypatch.setattr(
        "hiraku.agents.registry.shutil.which",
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
    monkeypatch.setattr("hiraku.agents.registry.shutil.which", lambda _name: None)

    registry = AgentRegistry()
    info = registry.inspect("codex")

    assert info.status is AgentStatus.UNAVAILABLE
    assert registry.inspect("codex") == info


def test_registry_caches_discovery_until_explicit_refresh(monkeypatch) -> None:
    monkeypatch.setattr("hiraku.agents.registry.shutil.which", lambda _name: None)
    registry = AgentRegistry()
    initial = registry.inspect("codex")
    monkeypatch.setattr(
        "hiraku.agents.registry.shutil.which",
        lambda name: "/usr/local/bin/codex-acp" if name == "codex-acp" else None,
    )

    assert registry.inspect("codex") == initial
    refreshed = registry.refresh()["codex"]
    assert refreshed.status is AgentStatus.INSTALLED
    assert refreshed.source == "executable"


def test_removed_executable_is_unavailable_after_refresh(monkeypatch) -> None:
    installed = True

    def which(name):
        if name == "codex-acp" and installed:
            return "/usr/local/bin/codex-acp"
        return None

    monkeypatch.delenv("HIRAKU_STUDIO_CODEX_ACP_COMMAND", raising=False)
    monkeypatch.setattr("hiraku.agents.registry.shutil.which", which)
    registry = AgentRegistry()
    assert registry.resolve("codex") == ["/usr/local/bin/codex-acp"]

    installed = False
    assert registry.resolve("codex") == ["/usr/local/bin/codex-acp"]
    assert registry.refresh()["codex"].status is AgentStatus.UNAVAILABLE
    assert registry.resolve("codex") is None


def test_custom_command_is_reported_as_configured(monkeypatch) -> None:
    monkeypatch.setenv("HIRAKU_STUDIO_CODEX_ACP_COMMAND", "/opt/acp/codex --quiet")
    monkeypatch.setattr(
        "hiraku.agents.registry.shutil.which",
        lambda value: value if value == "/opt/acp/codex" else None,
    )

    info = AgentRegistry().inspect("codex")

    assert info.status is AgentStatus.CONFIGURED
    assert info.command == ("/opt/acp/codex", "--quiet")
    assert info.source == "custom_command"


def test_missing_custom_command_has_actionable_reason(monkeypatch) -> None:
    monkeypatch.setenv("HIRAKU_STUDIO_CODEX_ACP_COMMAND", "/missing/codex")
    monkeypatch.setattr("hiraku.agents.registry.shutil.which", lambda _name: None)

    info = AgentRegistry().inspect("codex")

    assert info.status is AgentStatus.UNAVAILABLE
    assert "not found" in (info.reason or "")


def test_launchable_command_identifies_package_manager_fetch(monkeypatch) -> None:
    monkeypatch.delenv("HIRAKU_STUDIO_CODEX_ACP_COMMAND", raising=False)
    monkeypatch.setattr(
        "hiraku.agents.registry.shutil.which",
        lambda name: "/usr/bin/npx" if name == "npx" else None,
    )

    info = AgentRegistry().inspect("codex")

    assert info.status is AgentStatus.LAUNCHABLE
    assert info.source == "package_manager"
    assert "fetch" in (info.reason or "")
    assert info.command == (
        "/usr/bin/npx",
        "--yes",
        "@agentclientprotocol/codex-acp",
    )


def test_registry_only_discovers_supported_agents(monkeypatch) -> None:
    monkeypatch.setenv("HIRAKU_STUDIO_CUSTOM_ACP_COMMAND", "/usr/bin/custom-agent")
    monkeypatch.setattr("hiraku.agents.registry.shutil.which", lambda _name: None)

    agents = AgentRegistry().refresh()

    assert set(agents) == {"codex", "claude", "opencode", "antigravity"}
    unsupported = AgentRegistry().inspect("custom")
    assert unsupported.status is AgentStatus.UNAVAILABLE
    assert unsupported.command is None
