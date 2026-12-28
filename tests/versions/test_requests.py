"""The start and the end of a request: with a thread only if something needs one."""

import asyncio
import io
import threading
from collections.abc import Iterator
from typing import Any

import pytest
from django.core import signals
from django.core.asgi import get_asgi_application
from django.core.cache.backends.locmem import LocMemCache
from django.core.wsgi import get_wsgi_application
from django.http import HttpResponse

from .views import used


def ask(path: str) -> str:
    """As an ASGI server does."""
    sent: list[dict[str, Any]] = []
    asked = iter([{"type": "http.request", "body": b""}])

    async def receive() -> dict[str, Any]:
        for message in asked:
            return message
        await asyncio.Event().wait()  # the client stays
        raise AssertionError

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    scope = {"type": "http", "method": "GET", "path": path, "query_string": b"", "headers": []}
    app: Any = get_asgi_application()
    asyncio.run(app(scope, receive, send))
    assert sent[0]["status"] == 200, sent
    return b"".join(message.get("body", b"") for message in sent[1:]).decode()


@pytest.fixture
def made(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The threads that start meanwhile."""
    names: list[str] = []
    start = threading.Thread.start

    def told(self: threading.Thread) -> None:
        names.append(self.name)
        start(self)

    monkeypatch.setattr(threading.Thread, "start", told)
    return names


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
    assert ask(f"/{view}").isdigit()
    assert made == []


def test_the_connection_of_a_thread_is_closed(made: list[str]) -> None:
    """`CONN_MAX_AGE` is 0."""
    ask("/in_a_thread")
    assert len(made) == 1 and used.pop().closed


def test_the_receivers_of_a_project_are_called_as_before(connect: Any) -> None:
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
    assert {*seen[:2]} == {(True, False), (True, "async")} and {*seen[2:]} == {(False, False), (False, "async")}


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


def test_a_cache_with_something_to_close_is_closed(monkeypatch: pytest.MonkeyPatch, made: list[str]) -> None:
    ask("/with_a_cache")
    assert made == []

    closed = []
    monkeypatch.setattr(LocMemCache, "close", lambda self, **_: closed.append(self), raising=False)
    ask("/with_a_cache")
    assert len(closed) == 1 and len(made) == 1


def test_a_sync_server_closes_its_connections() -> None:
    from django.db import connection

    connection.ensure_connection()
    kept: Any = connection.connection
    environ = {"REQUEST_METHOD": "GET", "PATH_INFO": "/a_query", "SERVER_NAME": "x", "SERVER_PORT": "80"}
    app: Any = get_wsgi_application()
    answer = app({**environ, "wsgi.input": io.BytesIO()}, lambda *_: None)
    answer.close()
    assert kept.closed
