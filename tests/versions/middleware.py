"""Middleware in each of the styles that exist, for test_middleware.py."""

import threading
import time
from contextvars import ContextVar
from typing import Any

from asgiref.sync import iscoroutinefunction
from django.db import transaction
from django.http import HttpResponse
from django.utils.decorators import async_only_middleware, sync_and_async_middleware
from django.utils.deprecation import MiddlewareMixin

from .models import Tag

#: What ran, and whether that was in the thread of the event loop.
ran: list[tuple[str, bool]] = []


def _note(name: str) -> None:
    ran.append((name, threading.current_thread() is threading.main_thread()))


def sync_only(get_response: Any) -> Any:
    def middleware(request: Any) -> Any:
        _note("sync_only in")
        response = get_response(request)
        _note("sync_only out")
        return response

    return middleware


class Mixin(MiddlewareMixin):
    def process_request(self, request: Any) -> None:
        _note("mixin in")

    def process_view(self, request: Any, *_: Any) -> None:
        _note("mixin view")

    def process_response(self, request: Any, response: Any) -> Any:
        _note("mixin out")
        return response


class Queries:
    """Asks the database before and after the view."""

    def __init__(self, get_response: Any) -> None:
        self.get_response = get_response

    def __call__(self, request: Any) -> Any:
        before = Tag.objects.count()
        response = self.get_response(request)
        response["X-Tags"] = f"{before} {Tag.objects.count()}"
        return response


@async_only_middleware
def async_only(get_response: Any) -> Any:
    async def middleware(request: Any) -> Any:
        _note("async_only in")
        return await get_response(request)

    return middleware


@sync_and_async_middleware
def of_both_kinds(get_response: Any) -> Any:
    if not iscoroutinefunction(get_response):
        raise AssertionError("the async one is for async code")

    async def middleware(request: Any) -> Any:
        _note("of_both_kinds in")
        return await get_response(request)

    return middleware


def in_transaction(get_response: Any) -> Any:
    """As django-reversion."""

    def middleware(request: Any) -> Any:
        with transaction.atomic():
            response = get_response(request)
            if "undo" in request.GET:
                transaction.set_rollback(True)
            return response

    return middleware


class _WithInit(threading.local):
    def __init__(self, name: str) -> None:
        self.names = [name]


user = threading.local()
stack = _WithInit("first")
language: ContextVar[str] = ContextVar("language", default="")


def current_user(get_response: Any) -> Any:
    """As django-crum, and the middleware that many projects have written."""

    def middleware(request: Any) -> Any:
        user.name = request.GET["user"]
        stack.names.append(user.name)
        language.set(user.name)
        try:
            response = get_response(request)
            response["X-User"] = user.name
            return response
        finally:
            del user.name

    return middleware


def answers(get_response: Any) -> Any:
    return lambda request: HttpResponse("mine")


def fails(get_response: Any) -> Any:
    def middleware(request: Any) -> Any:
        raise ValueError("on purpose")

    return middleware


def blocks(get_response: Any) -> Any:
    def middleware(request: Any) -> Any:
        time.sleep(0.05)
        return get_response(request)

    return middleware


class Catches(MiddlewareMixin):
    def process_exception(self, request: Any, error: Exception) -> Any:
        return HttpResponse(f"caught {error}")
