import pytest

from hiraku.errors import RecordNotFoundError


def test_publication_preserves_vault_paths(project):
    vault = project.vault
    record = vault.load("root/a/a")
    source = vault.file_path(record.id)
    figures = source.parent / "figures"
    figures.mkdir()
    image = figures / "chart one.png"
    image.write_bytes(b"image bytes")
    outside = vault.root.parent / "outside.png"
    outside.write_bytes(b"outside")
    (figures / "outside.png").symlink_to(outside)
    (figures / ".hidden.png").write_bytes(b"hidden")
    (figures / "hidden-link.png").symlink_to(figures / ".hidden.png")

    assert vault.published_file("root/a/a.md") == source
    assert vault.published_file("root/a/figures/chart one.png") == image
    for path in (
        "../outside.png",
        "root/a/figures/outside.png",
        "root/a/figures/.hidden.png",
        "root/a/figures/hidden-link.png",
        "root/a/figures/missing.png",
        "root/a/figures",
    ):
        with pytest.raises(RecordNotFoundError):
            vault.published_file(path)


def test_dashboard_serves_raw_markdown_and_assets_under_base_url(project):
    pytest.importorskip("marimo")
    from starlette.applications import Starlette
    from starlette.authentication import AuthCredentials, AuthenticationBackend
    from starlette.middleware import Middleware
    from starlette.middleware.authentication import AuthenticationMiddleware
    from starlette.testclient import TestClient

    from hiraku.dashboard.server import RecordPublication

    class ReadAccess(AuthenticationBackend):
        async def authenticate(self, conn):
            if "authorization" in conn.headers:
                return AuthCredentials(["read"]), None
            return None

    client = TestClient(
        Starlette(
            middleware=[
                Middleware(AuthenticationMiddleware, backend=ReadAccess()),
                Middleware(
                    RecordPublication, prefix="/session/records/", vault=project.vault
                ),
            ]
        )
    )
    record_url = "/session/records/root/a/a.md"
    assert client.get(record_url).status_code == 403
    client.headers["authorization"] = "test"
    source = project.vault.file_path("root/a/a")
    response = client.get(record_url)
    assert response.content == source.read_bytes()
    assert response.headers["content-type"].startswith("text/markdown")
    assert response.headers["access-control-allow-origin"] == "null"

    image = project.vault.file_path("root/a/a").with_name("chart one.png")
    image.write_bytes(b"image bytes")
    response = client.get("/session/records/root/a/chart%20one.png")
    assert response.content == b"image bytes"
    assert response.headers["content-type"] == "image/png"
    asset_url = "/session/records/root/a/a"
    assert client.get(asset_url).status_code == 404
    source.with_suffix("").write_bytes(b"extensionless asset")
    assert client.get(asset_url).content == b"extensionless asset"
    assert client.get("/records/root/a/a.md").status_code == 404
