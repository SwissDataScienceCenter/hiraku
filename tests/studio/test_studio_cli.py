from click.testing import CliRunner

from hiraku.project import Project
from hiraku.record import Record, Vault
from hiraku.studio.cli import main


def test_connect_imports_local_records_and_configures_studio_storage(
    tmp_path, monkeypatch
) -> None:
    project = Project.create(tmp_path, install_skill=False, install_mcp=False)
    project.vault.create(
        "methods/baseline",
        type="method",
        title="Baseline",
        markdown="# Baseline protocol",
    )
    project.vault.create(
        "findings/existing",
        type="finding",
        title="Local copy",
        markdown="local version",
    )
    Vault(root=project.hiraku_dir / "recors").create(
        "notes/from-legacy-folder",
        type="note",
        title="Legacy folder record",
        markdown="still import this",
    )
    existing = Record(
        id="findings/existing",
        type="finding",
        title="Studio copy",
        markdown="Studio version",
    )
    saved = []

    class RemoteVaultStub:
        def __init__(self, api_url, project_id, token):
            assert (api_url, project_id, token) == (
                "http://localhost:5173",
                "digits",
                "runner-token",
            )

        def list(self):
            return [existing]

        def save(self, record):
            saved.append(record)

    monkeypatch.setattr("hiraku.studio.remote.RemoteVault", RemoteVaultStub)

    result = CliRunner().invoke(
        main,
        [
            "connect",
            "--project",
            str(tmp_path),
            "--api-url",
            "http://localhost:5173",
            "--project-id",
            "digits",
        ],
        input="runner-token\n",
    )

    assert result.exit_code == 0, result.output
    connected = Project.discover(tmp_path)
    assert connected.storage_backend == "studio"
    assert connected.studio_api_url == "http://localhost:5173"
    assert connected.studio_project_id == "digits"
    assert [(record.id, str(record.markdown)) for record in saved] == [
        ("methods/baseline", "# Baseline protocol"),
        ("notes/from-legacy-folder", "still import this"),
    ]
    assert "Imported 2 local records; skipped 1 already in Studio" in result.output
