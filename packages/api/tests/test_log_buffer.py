"""Tests for the log buffer."""

import asyncio
import threading
import time

import pytest
from yubal_api.services.log_buffer import LogBuffer


@pytest.mark.enable_socket
class TestSubscribe:
    """Tests for SSE subscriptions."""

    @pytest.mark.asyncio
    async def test_line_appended_from_a_thread_wakes_the_subscriber(self) -> None:
        """Logs come from download threads: they must reach an idle event loop."""
        buffer = LogBuffer()

        async with buffer.subscribe() as queue:
            thread = threading.Thread(target=buffer.append, args=("line",))
            started = time.monotonic()
            thread.start()
            # Nothing else is scheduled on the loop: only a thread-safe wake-up
            # delivers the line before the timeout
            line = await asyncio.wait_for(queue.get(), timeout=5)
            elapsed = time.monotonic() - started
            thread.join()

        assert line == "line"
        assert elapsed < 2

    @pytest.mark.asyncio
    async def test_full_queue_drops_the_oldest_line(self) -> None:
        buffer = LogBuffer()

        async with buffer.subscribe() as queue:
            total = LogBuffer.SUBSCRIBER_QUEUE_SIZE + 5
            for i in range(total):
                buffer.append(str(i))
            await asyncio.sleep(0)  # Let the scheduled puts run

            assert queue.qsize() == LogBuffer.SUBSCRIBER_QUEUE_SIZE
            assert queue.get_nowait() == "5"

    @pytest.mark.asyncio
    async def test_unsubscribes_on_exit(self) -> None:
        buffer = LogBuffer()

        async with buffer.subscribe():
            assert len(buffer._subscribers) == 1

        assert buffer._subscribers == []
