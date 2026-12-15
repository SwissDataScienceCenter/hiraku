"""Native ACP v2 agent for detached keeper integration tests."""

import asyncio
import uuid

from acp.experimental import v2


class MockAgentV2(v2.Agent):
    def __init__(self):
        self.connection = None
        self.messages = {}

    def on_connect(self, connection):
        self.connection = connection

    async def initialize(self, protocol_version, info, capabilities=None, **kwargs):
        return v2.schema.InitializeResponse(
            protocol_version=protocol_version,
            info=v2.schema.Implementation(name="mock-v2", version="1"),
            capabilities=v2.schema.AgentCapabilities(
                session=v2.schema.SessionCapabilities(
                    prompt=v2.schema.PromptCapabilities(),
                    mcp=v2.schema.McpCapabilities(
                        stdio=v2.schema.McpStdioCapabilities()
                    ),
                )
            ),
        )

    async def new_session(self, cwd, **kwargs):
        return v2.schema.NewSessionResponse(session_id="mock-v2-session")

    async def resume_session(self, session_id, cwd, **kwargs):
        return v2.schema.ResumeSessionResponse()

    async def prompt(self, session_id, prompt, **kwargs):
        message_id = str(uuid.uuid4())
        text = "".join(getattr(block, "text", "") for block in prompt)
        self.messages[session_id] = message_id
        await self.connection.session_update(
            session_id, v2.schema.RunningSessionStateUpdate()
        )
        await self.connection.session_update(
            session_id,
            v2.schema.UserMessageChunk(
                message_id=message_id,
                content=v2.schema.TextContentBlock(text=text),
            ),
        )
        asyncio.create_task(self._finish(session_id, message_id, text))
        return v2.schema.PromptResponse(message_id=message_id)

    async def _finish(self, session_id, message_id, text):
        await asyncio.sleep(0.02)
        await self.connection.session_update(
            session_id,
            v2.schema.AgentMessageChunk(
                message_id=f"agent-{message_id}",
                content=v2.schema.TextContentBlock(text=f"mock-v2: {text}"),
            ),
        )
        await self.connection.session_update(
            session_id,
            v2.schema.IdleSessionStateUpdate(stop_reason="end_turn"),
        )

    async def cancel_session(self, session_id, **kwargs):
        return None


if __name__ == "__main__":
    asyncio.run(v2.run_agent(MockAgentV2()))
