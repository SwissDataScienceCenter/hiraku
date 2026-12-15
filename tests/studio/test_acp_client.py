import asyncio
import inspect

import pytest
from acp import Client
from acp.exceptions import RequestError

from hiraku.agents.client import HirakuClient


def _callbacks():
    async def update(*_args, **_kwargs):
        return None

    async def permission(*_args, **_kwargs):
        return None

    async def auth(*_args, **_kwargs):
        return None

    async def elicitation(*_args, **_kwargs):
        return None

    return HirakuClient(update, permission, auth, elicitation)


def test_hiraku_client_implements_installed_sdk_client_surface():
    expected = {
        name
        for name, member in Client.__dict__.items()
        if not name.startswith("_") and callable(member)
    }
    implemented = {name for name in expected if name in HirakuClient.__dict__}

    assert implemented == expected
    assert not inspect.isabstract(HirakuClient)


def test_unsupported_client_requests_return_protocol_method_not_found():
    client = _callbacks()

    async def call():
        with pytest.raises(RequestError) as error:
            await client.read_text_file("session", "record.md")
        assert error.value.code == -32601
        with pytest.raises(RequestError) as extension_error:
            await client.ext_method("_unknown/request", {})
        assert extension_error.value.code == -32601

    asyncio.run(call())


def test_notification_callbacks_follow_notification_semantics():
    client = _callbacks()

    async def call():
        assert await client.complete_elicitation("elicitation-1") is None
        assert await client.ext_notification("_unknown/event", {}) is None

    asyncio.run(call())
