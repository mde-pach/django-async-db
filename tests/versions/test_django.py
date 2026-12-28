"""
What a new version of Django could break: each part of Django that this package replaces or calls, with each driver.

`python -m tests.versions.run` runs these, and only these, with every version of Django that pyproject.toml allows.
"""

import asyncio
import threading
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from django.contrib.contenttypes.models import ContentType
from django.contrib.sessions.backends.db import SessionStore
from django.core.exceptions import SynchronousOnlyOperation
from django.db import IntegrityError, connections, transaction
from django.db.models import Count, F, Prefetch
from django.db.models.signals import post_save

from django_async_db import atomic, on_threads, run_sync

from .conftest import DRIVERS
from .models import Author, Book, Tag

Test = Callable[[str], Awaitable[None]]


@pytest.fixture(params=DRIVERS)
def using(request: pytest.FixtureRequest) -> str:
    driver: str = request.param
    for model in (Book, Author, Tag):
        model.objects.using(driver).all().delete()
    return driver


def on_main_thread() -> bool:
    return threading.current_thread() is threading.main_thread()


def test_the_async_methods(using: str) -> None:
    async def main() -> None:
        authors, books = Author.objects.using(using), Book.objects.using(using)
        frank = await authors.acreate(name="Frank")
        assert await authors.aget_or_create(name="Frank") == (frank, False)
        jane, is_new = await authors.aupdate_or_create(name="Jane")
        assert is_new
        await books.abulk_create([Book(title=title, author=frank) for title in ("Dune", "Messiah")])
        emma = Book(title="Emma", author=jane)
        await emma.asave(using=using)
        emma.title = "Persuasion"
        await emma.asave()
        await emma.arefresh_from_db()
        assert emma.title == "Persuasion"
        assert await books.acount() == 3 and await books.filter(author=frank).aexists()
        assert await books.filter(author=frank).aupdate(price=F("price") + 5) == 2
        assert await books.aaggregate(found=Count("id")) == {"found": 3}
        assert [book.title async for book in books.order_by("title")] == ["Dune", "Messiah", "Persuasion"]
        assert [title async for title in books.filter(author=jane).values_list("title", flat=True)] == ["Persuasion"]
        last = await books.order_by("title").alast()
        assert last == emma
        found = await books.ain_bulk([emma.pk])
        assert found == {emma.pk: emma}
        assert (await emma.adelete())[0] == 1
        with pytest.raises(Book.DoesNotExist):
            await books.aget(title="Persuasion")

    asyncio.run(main())


def test_the_relations(using: str) -> None:
    async def main() -> None:
        frank: Any = await Author.objects.using(using).acreate(name="Frank")
        dune = await frank.books.acreate(title="Dune")
        first, second = [await Tag.objects.using(using).acreate(name=name) for name in ("a", "b")]
        await dune.tags.aadd(first, second)
        await dune.tags.aremove(first)
        assert [tag async for tag in dune.tags.all()] == [second]
        await dune.tags.aset([first])
        books = Book.objects.using(using)
        joined = await books.select_related("author").aget()
        assert joined.author.name == "Frank"
        [read] = [book async for book in books.prefetch_related("tags", Prefetch("author"))]
        assert [*read.tags.all()] == [first] and read.author == frank

    asyncio.run(main())


def test_the_values(using: str) -> None:
    values = {
        "price": Decimal("12.50"),
        "published": datetime(2026, 1, 2, 3, 4, 5, 678, tzinfo=UTC),
        "details": {"pages": [1, None, "é"]},
        "code": UUID(int=7),
    }

    async def main() -> None:
        frank: Any = await Author.objects.using(using).acreate(name="Frank")
        await frank.books.acreate(title="Dune", **values)
        assert await frank.books.values(*values).aget() == values
        assert await frank.books.filter(**values).acount() == 1
        assert await frank.books.filter(details__pages__0=1, published__year=2026, code__in=[UUID(int=7)]).aexists()

    asyncio.run(main())
    assert Book.objects.using(using).values(*values).get() == values  # as the sync driver reads them


def test_reading_by_parts(using: str) -> None:
    async def main() -> None:
        tags = Tag.objects.using(using)
        await tags.abulk_create([Tag(name=f"{number:02}") for number in range(20)])
        names = [tag.name async for tag in tags.order_by("name").aiterator(chunk_size=3)]
        assert names == [f"{number:02}" for number in range(20)]
        async for _ in tags.aiterator(chunk_size=3):
            break
        assert await tags.acount() == 20

    asyncio.run(main())


def test_no_thread_is_used(using: str) -> None:
    seen = []

    def receiver(**_: Any) -> None:
        seen.append(on_main_thread())

    async def async_receiver(**_: Any) -> None:
        await asyncio.sleep(0)
        seen.append(on_main_thread())

    async def main() -> None:
        assert not on_threads()
        await Tag.objects.using(using).acreate(name="a")

    for one in (receiver, async_receiver):
        post_save.connect(one, sender=Tag)
    try:
        asyncio.run(main())
    finally:
        for one in (receiver, async_receiver):
            post_save.disconnect(one, sender=Tag)
    assert seen == [True, True]


def test_transactions(using: str) -> None:
    async def main() -> None:
        tags, done = Tag.objects.using(using), []
        async with atomic(using):
            await tags.acreate(name="kept")
            transaction.on_commit(lambda: done.append(1), using=using)
            with suppress(ValueError):
                async with atomic(using):
                    await tags.acreate(name="undone")
                    raise ValueError
            assert not done
        assert done
        with pytest.raises(ValueError):
            async with atomic(using):
                await tags.acreate(name="undone")
                raise ValueError
        with pytest.raises(RuntimeError, match="durable"):
            async with atomic(using), atomic(using, durable=True):
                pass
        assert [tag.name async for tag in tags.all()] == ["kept"]

        author = Author.objects.using(using)
        await author.acreate(name="Frank")
        with pytest.raises(IntegrityError):
            await author.acreate(name="Frank")
        assert await author.acount() == 1

    asyncio.run(main())


def test_a_transaction_that_is_cancelled(using: str) -> None:
    async def main() -> None:
        tags, inside = Tag.objects.using(using), asyncio.Event()

        async def cut() -> None:
            async with atomic(using):
                await tags.acreate(name="undone")
                inside.set()
                await asyncio.Event().wait()

        task = asyncio.create_task(cut())
        await inside.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert await tags.acount() == 0

    asyncio.run(main())


def test_queries_at_the_same_time(using: str) -> None:
    """Each in its own transaction, which the others do not see."""

    async def main() -> None:
        tags, everyone = Tag.objects.using(using), asyncio.Barrier(3)

        async def add(name: str) -> int:
            async with atomic(using):
                await tags.acreate(name=name)
                await everyone.wait()
                count = await tags.acount()
                await everyone.wait()
                return count

        assert await asyncio.gather(*(add(name) for name in "abc")) == [1, 1, 1]
        assert await tags.acount() == 3

    asyncio.run(main())


def test_sync_code(using: str) -> None:
    def add() -> tuple[int, bool]:
        with transaction.atomic(using):
            Tag.objects.using(using).create(name="a")
        with connections[using].cursor() as cursor:
            cursor.execute("select count(*) from versions_tag where name = %s", ["a"])
            return cursor.fetchone()[0], on_main_thread()

    async def main() -> None:
        assert await run_sync(add) == (1, True)
        with pytest.raises(SynchronousOnlyOperation):
            Tag.objects.using(using).count()

    asyncio.run(main())
    assert add() == (2, True)  # with no event loop: Django's own connection


def test_what_django_adds_to_the_orm() -> None:
    """The database sessions and the content types have async methods of their own."""

    async def main() -> None:
        session = SessionStore()
        await session.aset("name", "Frank")
        await session.asave()
        assert await SessionStore(session.session_key).aget("name") == "Frank"
        assert await run_sync(ContentType.objects.get_for_model, Tag) == await ContentType.objects.aget(model="tag")

    asyncio.run(main())
