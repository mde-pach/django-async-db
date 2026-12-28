"""
The start and the end of a request, without a thread for those that need none.

What Django does (5.2 to 6.1): at the start and at the end of each request, receivers of its signals close the
connections that are too old, and the caches. They are sync, so an async request runs them in its thread, the one of its
`sync_to_async`, where its sync connections are. That thread is made for this if the request has none.

The problem: a request whose queries are all async still has a thread, from its start to its end.

Ours: a thread that does not exist has no connection to close. So these receivers are left out until something else has
made it, and `response.close`, which sends the last signal, runs on the event loop. When the request has a thread, uses a
cache that has something to close, or the project has sync receivers of its own for that signal, all is as in Django.

What it does not change: the middleware that Django gives is sync too, and makes a thread for each request.
"""

import asyncio
from typing import Any

from asgiref.sync import sync_to_async
from django.core import signals
from django.core.cache import caches, close_caches
from django.core.cache.backends.base import BaseCache
from django.core.handlers import asgi
from django.core.handlers.base import reset_urlconf
from django.db import close_old_connections, reset_queries
from django.dispatch import Signal

from .bridge import spawn
from .scopes import sync_thread


def _needs_no_thread() -> bool:
    """Whether this is async code whose `sync_to_async` has made no thread yet."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return sync_thread() is None


def _is_needed(receiver: Any) -> bool:
    """Whether a receiver has something to do for a request that has no thread."""
    if receiver is close_caches:
        # those of Django do nothing there, except with memcached
        return any(type(cache).close is not BaseCache.close for cache in caches.all(initialized_only=True))
    return receiver not in (close_old_connections, reset_queries)


class RequestSignal(Signal):
    """`request_started` and `request_finished`: the receivers that tidy connections need some."""

    def _live_receivers(self, sender: Any) -> Any:
        django: Any = super()
        sync_receivers, async_receivers = django._live_receivers(sender)
        if _needs_no_thread():
            sync_receivers = [receiver for receiver in sync_receivers if _is_needed(receiver)]
        return sync_receivers, async_receivers


def _sync_to_async(function: Any = None, **options: Any) -> Any:
    """For the handler of Django alone, which calls `response.close` with it."""
    call: Any = sync_to_async(function, **options)
    if getattr(function, "__name__", "") != "close":
        return call

    async def close() -> None:
        sender = getattr(function.__self__, "_handler_class", None)
        finished: Any = signals.request_finished
        # `reset_urlconf` changes a variable of this context
        if _needs_no_thread() and {*finished._live_receivers(sender)[0]} <= {reset_urlconf}:
            await spawn(function)
        else:
            await call()

    return close


def install() -> None:
    for signal in (signals.request_started, signals.request_finished):
        signal.__class__ = RequestSignal
    handler: Any = asgi
    handler.sync_to_async = _sync_to_async
