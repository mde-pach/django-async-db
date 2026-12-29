"""Sync middleware around async views: what Django does, without its threads."""

import asyncio
import threading
from collections.abc import Callable, Iterator
from typing import Any

import django
import pytest
from asgiref.sync import SyncToAsync
from django.conf import settings
from django.contrib.sessions.backends.db import SessionStore
from django.core.asgi import get_asgi_application
from django.db import connections
from django.dispatch import Signal
from django.test import override_settings
from django.utils.functional import SimpleLazyObject

from django_async_db import blocking, threadlocals

from . import middleware, views
from .asgi import ask, send_to
from .models import Tag

DEFAULT = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
Use = Callable[..., None]


@pytest.fixture
def use() -> Iterator[Use]:
    changed: list[Any] = []

    def used(*names: str, in_threads: tuple[str, ...] = ()) -> None:
        def paths(all: Any) -> list[str]:
            return [name if "." in name else f"{middleware.__name__}.{name}" for name in all]

        changed.append(override_settings(MIDDLEWARE=paths(names), ASYNC_DB_MIDDLEWARE_IN_THREADS=paths(in_threads)))
        changed[-1].enable()

    middleware.ran.clear()
    threadlocals._new(middleware.stack)  # asks a thread, the first time
    yield used
    for change in reversed(changed):
        change.disable()


@pytest.fixture(autouse=True)
def tags() -> Iterator[None]:
    yield
    Tag.objects.all().delete()
    connections["default"].close()


def test_those_of_django_have_no_thread(use: Use, made: list[str]) -> None:
    use(*DEFAULT)
    answer = ask("/a_query")
    assert answer.status == 200 and answer.headers["X-Frame-Options"] == "DENY"
    assert made == []


@pytest.mark.parametrize("name", ["sync_only", "Mixin", "Queries", "async_only", "of_both_kinds", "in_transaction"])
def test_each_style_has_no_thread(use: Use, made: list[str], name: str) -> None:
    use(name)
    assert ask("/a_query").status == 200
    assert made == []


def test_the_order_is_that_of_django(use: Use) -> None:
    use("sync_only", "Mixin", "async_only", "of_both_kinds", "Mixin", "sync_only")
    ask("/a_query")
    names = [name for name, _ in middleware.ran]
    assert names == [
        *("sync_only in", "mixin in", "async_only in", "of_both_kinds in", "mixin in", "sync_only in"),
        *("mixin view", "mixin view", "sync_only out", "mixin out", "mixin out", "sync_only out"),
    ]
    assert all(is_on_the_loop for _, is_on_the_loop in middleware.ran)


def test_its_queries(use: Use) -> None:
    use("Queries")
    assert ask("/create").headers["X-Tags"] == "0 2"


@pytest.mark.parametrize("around", [(), ("sync_only",), ("Queries",), ("Queries", "Mixin")])
def test_the_view_can_send_queries_at_the_same_time(use: Use, around: tuple[str, ...]) -> None:
    use(*around)
    assert ask("/at_once").body == "3"


def test_it_keeps_no_connection_during_the_view(use: Use) -> None:
    """Otherwise a few requests would have all those of the pool, and wait for each other."""
    use("Queries")
    options = connections["default"].settings_dict["OPTIONS"]
    connections["default"].settings_dict["OPTIONS"] = {**options, "pool": {"max_size": 1, "timeout": 2}}
    try:

        async def main() -> list[int]:
            app = get_asgi_application()
            return [one.status for one in await asyncio.gather(*(send_to(app, "/a_query") for _ in range(5)))]

        assert asyncio.run(main()) == [200] * 5
    finally:
        connections["default"].settings_dict["OPTIONS"] = options


def test_the_view_is_in_its_transaction(use: Use) -> None:
    use("in_transaction")
    assert ask("/create?undo=1").body == "2"
    assert Tag.objects.count() == 0
    assert ask("/create").body == "2"
    assert Tag.objects.count() == 2
    assert ask("/at_once").body == "1"


def test_a_client_that_leaves_undoes_the_transaction(use: Use) -> None:
    use("in_transaction", "Mixin")

    async def main() -> None:
        views.started = leaves = asyncio.Event()
        await send_to(get_asgi_application(), "/waits", leaves)
        assert leaves.is_set()

    asyncio.run(main())
    assert Tag.objects.count() == 0


@pytest.mark.parametrize("around", [(), ("Mixin",), ("Queries", "async_only")])
@pytest.mark.parametrize("in_threads", [(), ("current_user",)])
def test_what_it_keeps_for_the_request(use: Use, around: tuple[str, ...], in_threads: tuple[str, ...]) -> None:
    use(*around, "current_user", in_threads=in_threads)

    async def main() -> None:
        app = get_asgi_application()

        async def check(name: str) -> None:
            for path, body in (("/who", f"['{name} {name}'] {name}"), ("/sync_who", f"{name} {name}")):
                answer = await send_to(app, f"{path}?user={name}")
                assert answer.body == body and answer.headers["X-User"] == name

        await asyncio.gather(*(check(f"user{number}") for number in range(12)))

    asyncio.run(main())
    assert not hasattr(middleware.user, "name") and middleware.stack.names == ["first"]


def test_an_object_made_during_a_request() -> None:
    from asgiref.sync import ThreadSensitiveContext

    from django_async_db import run_sync

    class Later(threading.local):
        value = ""

    made: list[Later] = []

    async def request(name: str) -> str:
        async with ThreadSensitiveContext():

            def keep() -> None:
                made.append(made[0] if made else Later())
                made[0].value = name

            await run_sync(keep)
            await asyncio.sleep(0.01)
            return await run_sync(lambda: made[0].value)

    async def main() -> list[str]:
        return await asyncio.gather(*(request(name) for name in "abc"))

    assert asyncio.run(main()) == ["a", "b", "c"]
    assert made[0].value == ""


def test_one_that_answers_itself(use: Use) -> None:
    use("sync_only", "answers", "Mixin")
    assert ask("/a_query").body == "mine"
    assert [name for name, _ in middleware.ran] == ["sync_only in", "sync_only out"]


def test_one_that_fails(use: Use) -> None:
    use("sync_only", "fails")
    assert ask("/a_query").status == 500
    assert [name for name, _ in middleware.ran] == ["sync_only in", "sync_only out"]


def test_the_error_of_a_view(use: Use) -> None:
    use("sync_only", "Catches")
    assert ask("/fails").body == "caught in the view"
    use("sync_only")
    assert ask("/fails").status == 500


def test_one_that_stays_in_a_thread(use: Use) -> None:
    use("sync_only", "Mixin", "async_only", in_threads=("Mixin",))
    assert ask("/a_query").status == 200
    assert middleware.ran == [
        *(("sync_only in", True), ("mixin in", False), ("async_only in", True)),
        *(("mixin view", False), ("mixin out", False), ("sync_only out", True)),
    ]


def test_one_that_blocks_is_told(use: Use, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    use("sync_only", "blocks")
    monkeypatch.setattr(blocking, "limit", 0.03)
    monkeypatch.setattr(settings, "DEBUG", True)
    ask("/a_query")
    (warning,) = [record.getMessage() for record in caplog.records if record.name == "django_async_db"]
    assert "blocked the event loop" in warning and "middleware.py:" in warning and "in middleware" in warning


def test_a_session_is_read_and_saved(use: Use, made: list[str]) -> None:
    use(*DEFAULT)
    session = SessionStore()
    session["a"] = 1
    session.save()
    assert session.session_key and ask("/a_query").status == 200
    assert made == []


def test_a_sync_project_is_as_before(use: Use) -> None:
    from django.test import Client

    use("sync_only", "Mixin", "current_user", in_threads=("Mixin",))
    assert Client().get("/sync_who?user=x").content == b"x x"
    assert middleware.ran[0][0] == "sync_only in"


def test_what_is_lazy_stays_so(monkeypatch: pytest.MonkeyPatch) -> None:
    """All the objects of the program are looked at."""
    lazy = SimpleLazyObject(lambda: pytest.fail("it was asked"))
    monkeypatch.setattr(threadlocals, "_is_installed", False)
    monkeypatch.setattr(threadlocals, "_known", ())
    for name in ("__call__", "thread_handler"):
        monkeypatch.setattr(SyncToAsync, name, getattr(SyncToAsync, name))
    threadlocals.install()
    assert lazy is not None


def test_a_receiver_called_by_async_code(made: list[str]) -> None:
    """Such as that of Django for the last login."""
    signal = Signal()

    def receiver(**_: Any) -> int:
        return Tag.objects.count()

    signal.connect(receiver)
    ((called, count),) = asyncio.run(signal.asend(None))
    assert called is receiver and str(count) == "0"
    assert made == []


@pytest.mark.skipif(django.VERSION < (6, 0), reason="made for Django 6.0")
def test_the_async_paginator(made: list[str]) -> None:
    from django.core.paginator import AsyncPaginator

    async def main() -> list[str]:
        await Tag.objects.abulk_create(Tag(name=name) for name in "abc")
        page = await AsyncPaginator(Tag.objects.order_by("name"), 2).apage(1)
        return [tag.name for tag in await page.aget_object_list()]

    assert asyncio.run(main()) == ["a", "b"]
    assert made == []
