from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from hiraku.studio.api import StudioSettings, create_app


def test_settings_reads_ssh_hosts_and_stores_global_wandb_key(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    ssh = tmp_path / ".ssh/config"
    ssh.parent.mkdir()
    ssh.write_text(
        "Host alpha beta\n  HostName example.org\n  User researcher\nHost *\n"
    )
    monkeypatch.delenv("WANDB_API_KEY", raising=False)
    engine = create_engine(f"sqlite:///{tmp_path / 'db.sqlite'}")
    settings = StudioSettings(start_runner=False)
    with TestClient(create_app(engine=engine, settings=settings)) as client:
        response = client.get("/api/v1/settings")
        hosts = response.json()["ssh_hosts"]
        assert [host["name"] for host in hosts] == ["alpha", "beta"]
        assert hosts[0]["options"] == {"HostName": "example.org", "User": "researcher"}
        assert (
            client.put("/api/v1/settings", json={"wandb_api_key": "secret"}).status_code
            == 200
        )
        assert client.get("/api/v1/settings").json()["wandb_api_key_set"] is True
    assert (tmp_path / ".config/hiraku/studio.json").stat().st_mode & 0o777 == 0o600


def test_settings_checks_and_moves_data_directory(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    current = tmp_path / ".local/share/hiraku"
    current.mkdir(parents=True)
    (current / "marker").write_text("kept")
    engine = create_engine(f"sqlite:///{tmp_path / 'db.sqlite'}")
    settings = StudioSettings(start_runner=False)
    with TestClient(create_app(engine=engine, settings=settings)) as client:
        endpoint = "/api/v1/settings"
        check = client.put(endpoint, json={"check_data_dir": str(tmp_path / "new")})
        assert check.status_code == 200
        result = client.put(endpoint, json={"data_dir": str(tmp_path / "new")})
        assert result.status_code == 200
        assert (tmp_path / "new/marker").read_text() == "kept"
        assert not current.exists()
