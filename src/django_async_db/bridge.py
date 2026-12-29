"""
Sync code that waits for async code: how the ORM, which is sync, can use an async driver.

Python cannot `await` in a sync function. A greenlet is a function that can be paused anywhere, even deep in sync code.
`spawn` runs a function in one. When the function reaches the database, `wait` pauses it and gives the coroutine of the
driver to the event loop, which serves others meanwhile. The answer of the database then resumes the function.

SQLAlchemy does this for its own ORM, and we use its two functions. They cost a few microseconds for a query, where a
trip to a thread and back also needs that thread to be free.
"""

import asyncio
import sys
from collections.abc import Callable, Coroutine
from contextvars import ContextVar
from functools import wraps
from typing import Any, ParamSpec, TypeVar

from django.core.exceptions import SynchronousOnlyOperation
from sqlalchemy.util.concurrency import await_ as wait
from sqlalchemy.util.concurrency import greenlet_spawn
from sqlalchemy.util.concurrency import in_greenlet as is_bridged

from . import blocking, threadlocals

__all__ = ["bridged", "is_bridged", "spawn", "task_loop", "wait"]

P = ParamSpec("P")
T = TypeVar("T")

_spawn: Any = greenlet_spawn  # its own option is not one of the function
#: The loop of the task that a thread works for, within its transaction.
task_loop: ContextVar[asyncio.AbstractEventLoop | None] = ContextVar("task_loop", default=None)


def spawn(function: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> Coroutine[Any, Any, T]:
    """Run sync code on the event loop, which its queries let go. All of it goes through here."""
    running = threadlocals.separate(_spawn(function, *args, **kwargs))
    return running if blocking.limit is None else blocking.measured(running, function, blocking.limit)


def _is_async() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def bridged(function: Callable[..., Any]) -> Callable[..., Any]:
    """
    Let the threads of `sync_to_async` use the connection of their task: the loop does the work for them.

    An async connection belongs to its event loop. Within `async with atomic()`, code in a thread is still a part of the
    transaction, so each method of the driver that asks something to the database is run by the loop, and the thread
    waits. This costs the thread a trip to the loop for each query.
    """

    @wraps(function)
    def call(*args: Any, **kwargs: Any) -> Any:
        if is_bridged():
            return function(*args, **kwargs)
        loop = task_loop.get()
        if loop is None or _is_async():
            raise SynchronousOnlyOperation("You cannot call this from an async context - use run_sync.")
        return asyncio.run_coroutine_threadsafe(spawn(function, *args, **kwargs), loop).result()

    return call


def is_cut() -> bool:
    """Whether what runs is being ended from outside: its task is cancelled, or the program is stopped."""
    error = sys.exception()
    return error is not None and not isinstance(error, Exception)
