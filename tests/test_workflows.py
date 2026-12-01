from click.testing import CliRunner

from hiraku.cli import main


def test_workflow_commands_are_not_registered() -> None:
    result = CliRunner().invoke(main, ["--help"])
    assert result.exit_code == 0
    assert "workflow" not in result.output
