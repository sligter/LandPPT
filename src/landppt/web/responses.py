"""Response helpers for streams with task-local resources."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import aclosing

import anyio
from starlette.responses import StreamingResponse
from starlette.types import Send


class ClosingStreamingResponse(StreamingResponse):
    """Close the body in its consuming task, including on disconnect/cancellation."""

    async def stream_response(self, send: Send) -> None:
        try:
            await super().stream_response(send)
        finally:
            close = getattr(self.body_iterator, "aclose", None)
            if close is not None:
                # Starlette's disconnect listener cancels the streaming task.
                # Allow awaited cleanup to finish, but keep it in this task:
                # moving aclose() to another task breaks ContextVar token reset.
                with anyio.CancelScope(shield=True):
                    await close()


async def with_sse_heartbeat(
    frames: AsyncGenerator[str, None], interval_seconds: float = 10
) -> AsyncGenerator[str, None]:
    """Send SSE comments while waiting, with one task owning the source stream."""
    sender, receiver = anyio.create_memory_object_stream(1)

    async def produce():
        async with sender:
            try:
                async with aclosing(frames):
                    async for frame in frames:
                        await sender.send(frame)
            except Exception as error:
                await sender.send(error)

    producer = asyncio.create_task(produce())
    try:
        async with receiver:
            while True:
                with anyio.move_on_after(interval_seconds) as idle:
                    try:
                        frame = await receiver.receive()
                    except anyio.EndOfStream:
                        return
                if idle.cancelled_caught:
                    yield ": heartbeat\n\n"
                    continue
                if isinstance(frame, Exception):
                    raise frame
                yield frame
    finally:
        with anyio.CancelScope(shield=True):
            producer.cancel()
            await asyncio.gather(producer, return_exceptions=True)
