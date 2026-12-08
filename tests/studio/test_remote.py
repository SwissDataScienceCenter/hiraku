from io import BytesIO
from urllib.error import HTTPError

import pytest

from hiraku.errors import ValidationError
from hiraku.studio.remote import RemoteVault


def test_remote_vault_explains_runner_project_mismatch(monkeypatch) -> None:
    def reject_request(*args, **kwargs):
        raise HTTPError(
            "http://studio/api/v1/runner/projects/target/records",
            403,
            "Forbidden",
            {},
            BytesIO(b'{"detail":"Runner is not registered to this project"}'),
        )

    monkeypatch.setattr("hiraku.studio.remote.urlopen", reject_request)

    with pytest.raises(ValidationError, match="belongs to a different Studio project"):
        RemoteVault("http://studio", "target", "token").list()
