import subprocess
from contextlib import nullcontext

from click.testing import CliRunner

from hiraku.cli import main


def test_hiraku_exposes_studio_command() -> None:
    result = CliRunner().invoke(main, ["--help"])
    assert result.exit_code == 0
    assert "studio" in result.output
    assert "hiraku-studio" not in result.output
    assert "init-db" not in result.output
    assert "connect" not in result.output


def test_serve_starts_without_a_project(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HIRAKU_STUDIO_PROJECT_PATH", str(tmp_path))
    monkeypatch.setenv("HIRAKU_STUDIO_LOCAL_RUNNER", "false")
    monkeypatch.setattr("urllib.request.urlopen", lambda *args, **kwargs: nullcontext())
    monkeypatch.setattr("webbrowser.open", lambda _: True)
    calls = []

    class Process:
        def poll(self):
            return None

        def terminate(self):
            calls.append("terminated")

        def wait(self, timeout=None):
            return 0

    def popen(command, **kwargs):
        calls.append((command, kwargs))
        return Process()

    monkeypatch.setattr(subprocess, "Popen", popen)
    result = CliRunner().invoke(main, ["studio"])
    assert result.exit_code == 0, result.output
    assert "HIRAKU_STUDIO_PROJECT_PATH" not in calls[0][1]["env"]
    assert calls[0][0][3:5] == ["hiraku.studio.server:create_app", "--factory"]
    assert "http://127.0.0.1:8000" in result.output
    assert calls[-1] == "terminated"


def test_studio_reports_how_to_install_missing_dependencies(monkeypatch) -> None:
    monkeypatch.setattr("hiraku.studio.cli.find_spec", lambda _: None)

    result = CliRunner().invoke(main, ["studio"])

    assert result.exit_code == 1
    assert "uv tool install 'hiraku[studio]'" in result.output
