"""Deterministic ACP agent used by detached-keeper integration tests."""

import asyncio
import os

from acp import Agent, run_agent
from acp.interfaces import Client as AgentSideConnection
from acp.schema import (
    AgentCapabilities,
    AgentMessageChunk,
    ElicitationFormRequestMode,
    ElicitationSchema,
    InitializeResponse,
    LoadSessionResponse,
    NewSessionResponse,
    PermissionOption,
    PromptResponse,
    SessionCapabilities,
    SessionCloseCapabilities,
    SessionConfigOptionSelect,
    SessionConfigSelectGroup,
    SessionConfigSelectOption,
    SessionOptionsCapabilities,
    SetSessionConfigOptionResponse,
    TextContentBlock,
    ToolCallUpdate,
)


class MockAgent(Agent):
    def __init__(self):
        self.connection: AgentSideConnection | None = None
        self.setting = "careful"
        self.cancelled = asyncio.Event()

    def on_connect(self, conn: AgentSideConnection) -> None:
        self.connection = conn

    async def initialize(self, protocol_version, client_capabilities=None, **kwargs):
        return InitializeResponse(
            # This fixture implements ACP v1 only. When the client probes v2,
            # report the supported v1 version so negotiation can restart it.
            protocol_version=1,
            agent_capabilities=AgentCapabilities(
                load_session=True,
                session_capabilities=SessionCapabilities(
                    options=SessionOptionsCapabilities(),
                    close=SessionCloseCapabilities(),
                ),
            ),
        )

    async def new_session(self, cwd, mcp_servers=None, **kwargs):
        return NewSessionResponse(
            session_id="mock-native-session",
            config_options=[
                SessionConfigOptionSelect(
                    id="style",
                    name="Style",
                    type="select",
                    current_value=self.setting,
                    options=[
                        SessionConfigSelectGroup(
                            group="styles",
                            name="Styles",
                            options=[
                                SessionConfigSelectOption(
                                    value="careful", name="Careful"
                                ),
                                SessionConfigSelectOption(value="brief", name="Brief"),
                            ],
                        )
                    ],
                )
            ],
        )

    async def load_session(self, cwd, session_id, mcp_servers=None, **kwargs):
        if os.environ.get("HIRAKU_MOCK_RESTORE_FAIL") == "1":
            raise RuntimeError("mock restoration rejected")
        if os.environ.get("HIRAKU_MOCK_REPLAY") == "1":
            assert self.connection is not None
            await self.connection.session_update(
                session_id,
                AgentMessageChunk(content=TextContentBlock(text="historical replay")),
            )
        return LoadSessionResponse()

    async def set_config_option(self, config_id, session_id, value, **kwargs):
        assert config_id == "style" and value in {"careful", "brief"}
        self.setting = value
        return SetSessionConfigOptionResponse(
            config_options=[
                SessionConfigOptionSelect(
                    id="style",
                    name="Style",
                    type="select",
                    current_value=value,
                    options=[SessionConfigSelectOption(value=value, name=value)],
                )
            ]
        )

    async def cancel(self, session_id, **kwargs):
        self.cancelled.set()

    async def prompt(self, session_id, prompt, **kwargs):
        assert self.connection is not None
        text = " ".join(
            block.text for block in prompt if isinstance(block, TextContentBlock)
        )
        if "crash-agent" in text:
            os._exit(17)
        if "wait-forever" in text:
            await self.connection.session_update(
                session_id, AgentMessageChunk(content=TextContentBlock(text="started"))
            )
            self.cancelled.clear()
            await self.cancelled.wait()
            return PromptResponse(stop_reason="cancelled")
        if "slow-prompt" in text:
            await self.connection.session_update(
                session_id,
                AgentMessageChunk(content=TextContentBlock(text="working")),
            )
            await asyncio.sleep(0.5)
        if "permission" in text:
            response = await self.connection.request_permission(
                session_id,
                ToolCallUpdate(
                    tool_call_id="mock-tool",
                    title="Inspect data",
                    kind="execute",
                    status="in_progress",
                ),
                [
                    PermissionOption(
                        option_id="allow", name="Allow once", kind="allow_once"
                    ),
                    PermissionOption(
                        option_id="reject", name="Reject", kind="reject_once"
                    ),
                ],
            )
            answer = response.outcome.option_id if response.outcome else "cancelled"
        elif "elicit" in text:
            response = await self.connection.create_elicitation(
                "Provide a sample label",
                ElicitationFormRequestMode(
                    request_id="mock-elicit",
                    requested_schema=ElicitationSchema(
                        properties={"label": {"type": "string"}}, required=["label"]
                    ),
                ),
            )
            answer = str(response.content or response.action)
        else:
            answer = text
        await self.connection.session_update(
            session_id,
            AgentMessageChunk(
                content=TextContentBlock(text=f"mock[{self.setting}]: {answer}")
            ),
        )
        return PromptResponse(stop_reason="end_turn")


if __name__ == "__main__":
    asyncio.run(run_agent(MockAgent(), use_unstable_protocol=True))
