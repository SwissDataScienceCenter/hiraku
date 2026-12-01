from pathlib import PurePosixPath

import pytest

pytest.importorskip("marimo_studio")

from marimo_studio.view_providers.testing import check_provider


def test_legacy_html_provider_alias_publishes_vanilla_starter():
    views = check_provider("hiraku/html")
    assert PurePosixPath("index.html") in views[0].published
