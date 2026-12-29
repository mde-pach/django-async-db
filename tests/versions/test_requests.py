"""The start and the end of a request: with a thread only if something needs one."""

import asyncio
import io
import threading
from collections.abc import Iterator
from typing import Any

import pytest
from django.core import signals
from django.core.cache.backends.locmem import LocMemCache
from django.core.wsgi import get_wsgi_application
from django.http import HttpResponse

from .asgi import ask
from .views import used


@pytest.fixture
def connect() -> Iterator[Any]:
    connected_ones: list[Any] = []

    def connected(signal: Any, receiver: Any) -> None:
        signal.connect(receiver)
        connected_ones.append((signal, receiver))

    yield connected
    for signal, receiver in connected_ones:
        signal.disconnect(receiver)


@pytest.mark.parametrize("view", ["a_query", "in_parts"])
def test_async_queries_need_no_thread(made: list[str], view: str) -> None:
    assert ask(f"/{view}").body.isdigit()
    assert made == []


def test_the_connection_of_a_thread_is_closed(made: list[str]) -> None:
    """`CONN_MAX_AGE` is 0."""
    ask("/in_a_thread")
    assert len(made) == 1 and used.pop().closed


def test_the_receivers_of_a_project_are_called(connect: Any, made: list[str]) -> None:
    seen: list[tuple[bool, Any]] = []

    def receiver(signal: Any, **_: Any) -> None:
        seen.append((signal is signals.request_started, threading.current_thread() is threading.main_thread()))

    async def async_receiver(signal: Any, **_: Any) -> None:
        seen.append((signal is signals.request_started, "async"))

    for signal in (signals.request_started, signals.request_finished):
        connect(signal, receiver)
        connect(signal, async_receiver)
    ask("/a_query")
    # Django 5.2 runs both kinds at the same time
    assert {*seen[:2]} == {(True, True), (True, "async")} and {*seen[2:]} == {(False, True), (False, "async")}
    assert made == []


def test_an_async_receiver_needs_no_thread(connect: Any, made: list[str]) -> None:
    seen = []

    async def receiver(**_: Any) -> None:
        await asyncio.sleep(0)
        seen.append(1)

    connect(signals.request_finished, receiver)
    ask("/a_query")
    assert seen == [1] and made == []


def test_what_the_response_holds_is_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    closed = []
    close = HttpResponse.close

    def told(self: HttpResponse) -> None:
        close(self)
        closed.append(self.closed)

    monkeypatch.setattr(HttpResponse, "close", told)
    ask("/a_query")
    assert closed == [True]


def test_a_cache_is_closed(monkeypatch: pytest.MonkeyPatch, made: list[str]) -> None:
    closed = []
    monkeypatch.setattr(LocMemCache, "close", lambda self, **_: closed.append(self), raising=False)
    ask("/with_a_cache")
    assert len(closed) == 1 and made == []


def test_a_sync_server_closes_its_connections() -> None:
    from django.db import connection

    connection.ensure_connection()
    kept: Any = connection.connection
    environ = {"REQUEST_METHOD": "GET", "PATH_INFO": "/a_query", "SERVER_NAME": "x", "SERVER_PORT": "80"}
    app: Any = get_wsgi_application()
    answer = app({**environ, "wsgi.input": io.BytesIO()}, lambda *_: None)
    answer.close()
    assert kept.closed
