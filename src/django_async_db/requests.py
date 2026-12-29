"""
The start and the end of a request, without a thread for those that have none.

What Django does (5.2 to 6.1): it sends `request_started` and `request_finished`, and runs their sync receivers in the
thread of the request. Two are Django's own: they close the connections of that thread that are too old, and forget its
queries. The end of a response is run in it as well.

The problem: a request whose queries are all async has no thread, and one is made only to find nothing to close.

Ours: what is about the connections of the thread runs there, if the request has one. All the rest runs on the event
loop: the receivers of a project or a library, and the end of the response.
"""

import asyncio
from typing import Any

from asgiref.sync import sync_to_async
from django.core import signals
from django.core.handlers import asgi
from django.db import close_old_connections, reset_queries
from django.dispatch import Signal

from .scopes import has_drivers, run_sync, sync_thread

_OF_THE_THREAD = (close_old_connections, reset_queries)


def _is_async() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return has_drivers()


class RequestSignal(Signal):
    """`request_started` and `request_finished`."""

    def _live_receivers(self, sender: Any) -> Any:
        django: Any = super()
        sync_receivers, async_receivers = django._live_receivers(sender)
        if _is_async():
            sync_receivers = [one for one in sync_receivers if one not in _OF_THE_THREAD]
        return sync_receivers, async_receivers

    async def asend(self, sender: Any, **named: Any) -> Any:
        await self.tidy(sender)
        return await super().asend(sender, **named)

    async def tidy(self, sender: Any) -> None:
        """Do what is about the connections of the thread of this request, if it has one."""
        if not has_drivers() or sync_thread() is None:
            return
        django: Any = super()
        for receiver in django._live_receivers(sender)[0]:
            if receiver in _OF_THE_THREAD:
                await sync_to_async(receiver)(signal=self, sender=sender)


def _sync_to_async(function: Any = None, **options: Any) -> Any:
    """For the handler of Django alone, which calls `response.close` with it."""
    if getattr(function, "__name__", "") != "close" or not has_drivers():
        return sync_to_async(function, **options)

    async def close() -> None:
        try:
            await run_sync(function)
        finally:
            finished: Any = signals.request_finished
            await finished.tidy(getattr(function.__self__, "_handler_class", None))

    return close


def install() -> None:
    for signal in (signals.request_started, signals.request_finished):
        signal.__class__ = RequestSignal
    handler: Any = asgi
    handler.sync_to_async = _sync_to_async
