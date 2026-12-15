"""Protocol negotiation tests against agents served by the official SDKs."""

import asyncio
import os
import sys
from pathlib import Path

from hiraku.agents.client import HirakuClient
from hiraku.agents.client_v2 import HirakuClientV2
from hiraku.agents.protocol import negotiated_agent, session_protocol_version

FIXTURES = Path(__file__).parent / "fixtures" / "acp"


def test_v1_default_and_opt_in_negotiation_preserve_recovery_version():
    assert (
        session_protocol_version(None, has_native_session=False, enable_v2=False) == 1
    )
    assert (
        session_protocol_version(None, has_native_session=False, enable_v2=True) is None
    )
    assert session_protocol_version(None, has_native_session=True, enable_v2=True) == 1
    assert session_protocol_version(2, has_native_session=True, enable_v2=False) == 2


async def _noop(*args, **kwargs):
    return None


def _clients():
    return (
        HirakuClientV2(_noop, _noop, _noop, _noop),
        HirakuClient(_noop, _noop, _noop, _noop),
    )


def test_auto_negotiation_restarts_with_v1_for_v1_agent():
    async def run():
        client_v2, client_v1 = _clients()
        async with negotiated_agent(
            client_v2,
            client_v1,
            [sys.executable, str(FIXTURES / "mock_agent.py")],
            Path.cwd(),
            dict(os.environ),
        ) as (_connection, _process, version, initialized):
            assert version == 1
            assert initialized.protocol_version == 1

    asyncio.run(run())


def test_auto_negotiation_keeps_native_v2_connection():
    async def run():
        client_v2, client_v1 = _clients()
        async with negotiated_agent(
            client_v2,
            client_v1,
            [sys.executable, str(FIXTURES / "mock_agent_v2.py")],
            Path.cwd(),
            dict(os.environ),
        ) as (_connection, _process, version, initialized):
            assert version == 2
            assert initialized.protocol_version == 2

    asyncio.run(run())
