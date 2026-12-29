"""An urgent question never waits long, in the API and in the Claude Code server.

The words are checked in the event loop, so that needs no worker thread. The answer itself does. With every thread busy it could
start a minute later, and the phone numbers with it.
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

import anyio
import anyio.to_thread

PATIENCE = 10  # seconds for a complete answer. After that the numbers go out alone

_left: set[asyncio.Task] = set()  # held until they end, so that none is thrown away while its thread still works


async def in_time[T](work: Callable[[], Awaitable[T]]) -> T | None:
    """What work() returns, or None: at once if every worker thread is busy, or after PATIENCE seconds.

    The caller then shows the numbers. Work that still waits for a thread is given up. A thread that has begun finishes, so its
    question and answer are stored as usual, and what it returns goes nowhere."""
    if anyio.to_thread.current_default_thread_limiter().available_tokens <= 0:
        return None
    scope = anyio.CancelScope()

    async def go() -> T | None:
        with scope:
            return await work()

    task = asyncio.create_task(go())
    _left.add(task)
    task.add_done_callback(_forget)
    done, _ = await asyncio.wait({task}, timeout=PATIENCE)
    if done:
        return task.result()
    scope.cancel()
    return None


def _forget(task: asyncio.Task) -> None:
    _left.discard(task)
    if not task.cancelled():
        task.exception()  # looked at, so that asyncio does not log it with its message
