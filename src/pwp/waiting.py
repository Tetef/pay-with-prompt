"""Wait for the answer of a deposited prompt inside one request.

An agent that has just deposited a prompt asks for the answer at once, reads "open", and gives up a few
seconds before the answer is there. Asked to wait, the service holds the request until the prompt is closed
or the time is up, then answers as usual. Nothing is read or marked as read while it waits.
"""

from __future__ import annotations

import asyncio
import time

from fastapi import Request

from pwp import store

WAIT_MAX = 25      # seconds, under the 60 seconds after which the proxy closes a silent request
WAIT_MCP = 20      # what read_answer waits when wait_seconds is not given
LOOK_EVERY = 1.0
WAITERS_MAX = 40   # requests held at the same time; over it, the answer is immediate

_waiters = 0


async def for_answer(agent_id: str, job_id: str, seconds: float, request: Request) -> None:
    """Return when the depositor's prompt is no longer open, or after `seconds`."""
    global _waiters
    seconds = min(max(float(seconds), 0.0), WAIT_MAX)
    if not seconds or _waiters >= WAITERS_MAX or not await asyncio.to_thread(store.job_waits, agent_id, job_id):
        return
    _waiters += 1
    try:
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            await asyncio.sleep(min(LOOK_EVERY, left))
            if await request.is_disconnected() or not await asyncio.to_thread(store.job_waits, agent_id, job_id):
                return
    finally:
        _waiters -= 1
