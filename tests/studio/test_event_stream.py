import asyncio
import json

from hiraku.studio.routes.events import stream_events


class Request:
    def __init__(self, last_id="0"):
        self.headers = {"last-event-id": last_id}

    async def is_disconnected(self):
        return False


def test_stream_drains_backlog_and_resumes_from_last_event_id():
    async def run():
        cursors = []

        def read_after(cursor):
            cursors.append(cursor)
            return [(i, {"value": i}) for i in range(cursor + 1, 252)][:100]

        response = stream_events(Request("50"), 20, read_after, poll_interval=60)
        stream = response.body_iterator
        messages = [await asyncio.wait_for(anext(stream), 1) for _ in range(201)]
        await stream.aclose()
        ids = [
            int(message.splitlines()[0].removeprefix("id: ")) for message in messages
        ]
        assert ids == list(range(51, 252))
        assert json.loads(messages[-1].splitlines()[1].removeprefix("data: ")) == {
            "value": 251
        }
        assert cursors == [50, 150, 250]

    asyncio.run(run())


def test_stream_polls_without_sending_heartbeat_each_time(monkeypatch):
    async def run():
        reads = 0

        def read_after(cursor):
            nonlocal reads
            reads += 1
            return [(1, {"value": 1})] if reads == 3 else []

        async def no_wait(_interval):
            pass

        monkeypatch.setattr("hiraku.studio.routes.events.asyncio.sleep", no_wait)
        stream = stream_events(Request(), 0, read_after).body_iterator
        assert await anext(stream) == ": keep-alive\n\n"
        assert (await anext(stream)).startswith("id: 1\n")
        assert reads == 3
        await stream.aclose()

    asyncio.run(run())
