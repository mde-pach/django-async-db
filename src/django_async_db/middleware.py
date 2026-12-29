"""
Sync middleware around async views, without a thread.

What Django does (5.2 to 6.1): `BaseHandler.load_middleware` gives sync middleware a thread. One that is only sync keeps
it until the view has answered. One made with `MiddlewareMixin`, as are all those of Django, goes there and back for
`process_request`, and again for `process_response`.

The problem: a single one is enough for each request to have a thread, even if all its queries are async. What they ask
the database is sync too, on a connection of that thread.

Ours: they run on the event loop, as the ORM does. Those that follow each other are given to Django as sync, so they
call each other as in a sync project, all in one greenlet. It waits only when the last one calls the view, or during a
query. Middleware that has async code of its own is left as it is.

While the view runs, they give their connection back, unless one of them has opened a transaction: the view is then a
part of it, as in a sync project.

What it does not change: a sync view has a thread. And one that is slow for another reason than a query, such as an HTTP
call, stops the event loop: see `blocking.py`. The setting ASYNC_DB_MIDDLEWARE_IN_THREADS has the paths of those that
have to stay in a thread, such as one of a library that can't be changed.
"""

from collections.abc import Callable
from contextvars import ContextVar
from functools import partial
from types import MethodType
from typing import Any

from asgiref.sync import async_to_sync, markcoroutinefunction, sync_to_async
from django.conf import settings
from django.core.handlers import base as django_base
from django.utils.deprecation import MiddlewareMixin

from .bridge import is_bridged
from .scopes import has_drivers, open_scope, outside, run_sync

base: Any = django_base  # its stubs lack what is used here
#: What Django asks to know whether a middleware is async.
_is_async = base.iscoroutinefunction
#: While Django loads the middleware of an async project, whose databases all have an async driver.
_is_loading: ContextVar[bool] = ContextVar("is_loading", default=False)


def _has_no_async_code(middleware: Any) -> bool:
    """Whether all that is async in it, if anything, is what `MiddlewareMixin` does to call its sync methods."""
    if not getattr(middleware, "sync_capable", True):
        return False
    if not getattr(middleware, "async_capable", False):
        return True
    return (
        isinstance(middleware, type)
        and issubclass(middleware, MiddlewareMixin)
        and all(getattr(middleware, name) is getattr(MiddlewareMixin, name) for name in ("__call__", "__acall__"))
        and not any(_is_async(getattr(middleware, name, None)) for name in ("process_request", "process_response"))
    )


def _only(is_async: bool, middleware: Any) -> Any:
    """The same, of which Django sees one kind only."""

    def made(get_response: Any) -> Any:
        return middleware(get_response)

    vars(made).update(sync_capable=not is_async, async_capable=is_async)
    return made


class _InThread:
    """Sync middleware that has to stay in a thread, seen as async by those around it."""

    def __init__(self, middleware: Any, get_response: Any) -> None:
        itself: Any = self
        markcoroutinefunction(itself)
        made = middleware(async_to_sync(get_response))
        self.call = sync_to_async(made)
        for name in ("process_view", "process_template_response"):
            if hook := getattr(made, name, None):
                setattr(self, name, MethodType(_called(sync_to_async(hook)), made))  # Django shows whose it is
        if hook := getattr(made, "process_exception", None):
            self.process_exception = hook

    async def __call__(self, request: Any) -> Any:
        return await self.call(request)


def _called(hook: Callable[..., Any]) -> Any:
    async def call(_: Any, *args: Any) -> Any:
        return await hook(*args)

    return call


def _on_the_loop(function: Callable[..., Any]) -> Callable[..., Any]:
    async def call(*args: Any, **kwargs: Any) -> Any:
        return await run_sync(function, *args, **kwargs)

    return call


def _waited_for(handler: Callable[..., Any]) -> Callable[..., Any]:
    """The view, or async middleware, for the sync middleware around it."""
    wait_for = async_to_sync(handler)

    def get_response(request: Any) -> Any:
        scope = open_scope()
        if scope is None or not is_bridged():
            return wait_for(request)
        return async_to_sync(partial(outside, partial(handler, request), scope.let_go()))()

    return get_response


def install() -> None:
    handler = base.BaseHandler
    load, adapted, imported = handler.load_middleware, handler.adapt_method_mode, base.import_string

    def load_middleware(self: Any, is_async: bool = False) -> None:
        loading = _is_loading.set(is_async and has_drivers())
        try:
            load(self, is_async)
        finally:
            _is_loading.reset(loading)

    def import_string(path: str) -> Any:
        """For the handler of Django alone, which imports its middleware with it."""
        middleware = imported(path)
        if not _is_loading.get():
            return middleware
        if path in getattr(settings, "ASYNC_DB_MIDDLEWARE_IN_THREADS", ()):
            return _only(True, partial(_InThread, middleware))
        return _only(not _has_no_async_code(middleware), middleware)

    def adapt_method_mode(
        self: Any, is_async: bool, method: Any, method_is_async: Any = None, *args: Any, **options: Any
    ) -> Any:
        was_async = _is_async(method) if method_is_async is None else method_is_async
        if not _is_loading.get() or is_async == was_async:
            return adapted(self, is_async, method, method_is_async, *args, **options)
        return _on_the_loop(method) if is_async else _waited_for(method)

    base.import_string = import_string
    handler.load_middleware = load_middleware
    handler.adapt_method_mode = adapt_method_mode
