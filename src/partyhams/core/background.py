"""Run a blocking call off the event loop without ever delaying the app's exit.

``loop.run_in_executor`` uses worker threads that the loop waits for when it closes, so
a download stuck on a dead connection would hold up quitting until it timed out. A
daemon thread is simply left behind.
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
from collections.abc import Callable


async def run_detached[T](func: Callable[[], T]) -> T:
    """Await ``func()`` run in a daemon thread. Cancelling abandons the thread."""
    loop = asyncio.get_running_loop()
    future: asyncio.Future[T] = loop.create_future()

    def deliver(result: T | None, error: BaseException | None) -> None:
        if future.done():
            return  # cancelled meanwhile
        if error is not None:
            future.set_exception(error)
        else:
            future.set_result(result)  # type: ignore[arg-type]

    def work() -> None:
        result, error = None, None
        try:
            result = func()
        except Exception as exc:  # noqa: BLE001 - handed to the awaiting task
            error = exc
        # The loop may have closed while we were busy; then nobody wants the result.
        with contextlib.suppress(Exception):
            if not loop.is_closed():
                loop.call_soon_threadsafe(deliver, result, error)

    threading.Thread(target=work, name="partyhams-fetch", daemon=True).start()
    return await future
