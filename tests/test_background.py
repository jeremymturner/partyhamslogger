"""Detached background calls: results, errors, and never holding up the exit."""

from __future__ import annotations

import asyncio
import threading

import pytest

from partyhams.core.background import run_detached


async def test_result_and_error_come_back():
    assert await run_detached(lambda: 42) == 42

    def fail():
        raise OSError("offline")

    with pytest.raises(OSError, match="offline"):
        await run_detached(fail)


def test_a_stuck_call_does_not_hold_up_closing_the_loop():
    release, started, threads = threading.Event(), threading.Event(), []

    def stuck():
        threads.append(threading.current_thread())
        started.set()
        release.wait(10)

    async def go():
        task = asyncio.create_task(run_detached(stuck))
        while not started.is_set():
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())  # would wait here if the loop owned the thread
    assert threads[0].is_alive() and threads[0].daemon
    release.set()
    threads[0].join(2)  # finishing after the loop has closed is harmless
    assert not threads[0].is_alive()
