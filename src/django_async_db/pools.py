"""
The open connections of an event loop, kept for the next queries.

Django keeps one connection per thread. With async code there is one thread for all requests, so it would be one
connection for all of them, and each waits for the others. Here each query, or transaction, borrows one from a pool: that
of SQLAlchemy, whose size is `OPTIONS["pool"]`.

There is a pool for each database and each event loop, as an async connection only works in the loop that opened it.
They are closed when the loop ends.
"""

import asyncio
from collections.abc import AsyncGenerator, Callable
from typing import Any
from weakref import WeakKeyDictionary

from sqlalchemy.pool import AsyncAdaptedQueuePool

from .bridge import spawn, wait


class Pool(AsyncAdaptedQueuePool):
    """Once closed, it does not keep the connections that come back late."""

    is_closed = False

    def dispose(self) -> None:
        self.is_closed = True
        super().dispose()


class _Pools(dict[Any, tuple[Any, Pool]]):
    end: AsyncGenerator[None]

    def __init__(self) -> None:
        super().__init__()
        #: the readings that keep a connection between two queries
        self.streams: set[Any] = set()
        #: the tasks that end some of them
        self.ending: set[asyncio.Task[None]] = set()


_pools: WeakKeyDictionary[asyncio.AbstractEventLoop, _Pools] = WeakKeyDictionary()


def pools_in_use() -> _Pools | None:
    """Those of the running loop, if a connection was taken since they were closed."""
    return _pools.get(asyncio.get_running_loop())


def pool_of(options: Any, make: Callable[[], Pool]) -> tuple[_Pools, Pool]:
    """That of a database, and those of the loop, from bridged code. `options` is its part of the settings."""
    loop = asyncio.get_running_loop()
    if loop not in _pools:
        _pools[loop] = pools = _Pools()
        pools.end = _closing(pools)
        wait(anext(pools.end))
    pools = _pools[loop]
    key = id(options), options["NAME"]  # the name changes when Django tests
    if key not in pools:
        pools[key] = options, make()  # with the options, so that nothing else gets their id
    return pools, pools[key][1]


async def _closing(pools: _Pools) -> AsyncGenerator[None]:
    """
    `asyncio.run`, like the servers, ends the generators of the loop before it closes it.

    It closes these pools and no other: `close_pools` may have been called since, and newer ones be in use.
    """
    try:
        yield
    finally:
        if pools_in_use() is pools:
            del _pools[asyncio.get_running_loop()]
        await asyncio.gather(*pools.ending, return_exceptions=True)
        for stream in [*pools.streams]:
            await spawn(stream.end)
        for _, pool in pools.values():
            await spawn(pool.dispose)


async def close_pools() -> None:
    """
    Close the async connections of the running event loop.

    The end of `asyncio.run`, or of the server, does it: this is to close them before. Another query opens some again.
    """
    if pools := _pools.pop(asyncio.get_running_loop(), None):
        await pools.end.aclose()
