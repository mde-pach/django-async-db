"""
What goes wrong in production: requests cut at any moment, connections that die, a pool that is empty, many tasks at once.

After those of SQLAlchemy, asyncpg and psycopg. A cut is made after a number of steps, not of seconds: each moment at which
the event loop is let go is tried, in the same order each time.
"""

import asyncio
import gc
import os
import random
from collections.abc import AsyncIterator, Awaitable, Callable, Generator, Iterator
from contextlib import suppress
from contextvars import Context, ContextVar
from functools import partial
from typing import Any

import pytest
import pytest_asyncio
from django.contrib.auth.models import Group
from django.db import DatabaseError, InterfaceError, OperationalError, connection, connections, models, transaction
from django.db.models import F, Sum

from django_async_db import atomic, close_pools, run_sync
from django_async_db.pools import _pools, pools_in_use

ENGINE = os.environ["DATABASE"]
if ENGINE == "sqlite3":
    pytest.skip("Django's threads: there is no connection of ours", allow_module_level=True)

pytestmark = pytest.mark.asyncio

NUMBER = "select pg_backend_pid()" if ENGINE == "postgresql" else "select connection_id()"
KILL = "select pg_terminate_backend({}, 5000)" if ENGINE == "postgresql" else "kill {}"


class Account(models.Model):
    balance = models.IntegerField(default=100)

    class Meta:
        app_label = "robustness"


@pytest.fixture
def accounts(databases: None) -> Iterator[None]:
    for change in ("create_model", "delete_model"):
        with connection.schema_editor() as editor:
            getattr(editor, change)(Account)
        connection.close()
        if change == "create_model":
            yield


@pytest_asyncio.fixture
async def small_pool(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    """The other database has one connection for all."""
    options = connections["other"].settings_dict["OPTIONS"]
    await close_pools()
    with monkeypatch.context() as patched:
        patched.setitem(options, "pool", {"max_size": 1, "timeout": 0.2})
        yield
    await close_pools()


class CutAfter:
    """Awaits something, and cancels the task as it waits for the nth time."""

    def __init__(self, awaited: Awaitable[Any], steps: int) -> None:
        self.awaited = awaited
        self.steps = steps

    def __await__(self) -> Generator[Any, Any, Any]:
        running = self.awaited.__await__()
        task = asyncio.current_task()
        assert task
        answer = error = None
        while True:
            try:
                waited = running.send(answer) if error is None else running.throw(error)
            except StopIteration as end:
                return end.value
            if self.steps == 0:
                task.get_loop().call_soon(task.cancel)
            self.steps -= 1
            answer = error = None
            try:
                answer = yield waited
            except BaseException as raised:  # noqa: BLE001 - for what is awaited
                error = raised


async def cut_after(steps: int, work: Callable[[], Awaitable[Any]]) -> bool:
    """Whether it was cut before its end."""

    async def main() -> None:
        await CutAfter(work(), steps)

    task = asyncio.create_task(main())
    try:
        await asyncio.wait([task])
    finally:  # another task of the test has failed: this one must not keep its transaction
        if not task.done():
            task.cancel()
            await asyncio.wait([task])
    if not task.cancelled():
        task.result()
    return task.cancelled()


def settle() -> None:
    """A commit may be on its way when its task is cut: the server gives this lock once such transactions have ended."""
    with transaction.atomic(), connection.cursor() as cursor:
        if ENGINE == "postgresql":
            cursor.execute("lock table auth_group in access exclusive mode")
        else:
            cursor.execute("lock tables auth_group write")
            cursor.execute("unlock tables")


async def names() -> list[str]:
    return [group.name async for group in Group.objects.order_by("name")]


# cuts


async def read() -> None:
    await Group.objects.filter(name="kept").afirst()


async def read_by_parts() -> None:
    async for _group in Group.objects.aiterator(chunk_size=1):
        pass


async def write() -> None:
    async with atomic():
        await Group.objects.acreate(name="a")
        await Group.objects.acreate(name="b")


async def write_nested() -> None:
    async with atomic():
        await Group.objects.acreate(name="a")
        async with atomic():
            await Group.objects.acreate(name="b")


async def write_in_sync_code() -> None:
    def add() -> None:
        with transaction.atomic():
            for name in "ab":
                Group.objects.create(name=name)

    await run_sync(add)


async def write_together() -> None:
    async with atomic():
        await asyncio.gather(*[Group.objects.acreate(name=name) for name in "ab"])


@pytest.mark.parametrize("is_connected", [True, False], ids=["connected", "connecting"])
@pytest.mark.parametrize(
    "work", [read, read_by_parts, write, write_nested, write_in_sync_code, write_together], ids=lambda one: one.__name__
)
async def test_a_task_can_be_cut_anywhere(work: Callable[[], Awaitable[None]], is_connected: bool) -> None:
    """Then all is written or nothing, the next query has its own answer, and no connection is lost."""
    await Group.objects.acreate(name="kept")
    for steps in range(1000):
        if not is_connected:
            await close_pools()
        was_cut = await cut_after(steps, work)
        await run_sync(settle)
        found = await names()
        assert found in (["kept"], ["a", "b", "kept"]), steps
        await Group.objects.exclude(name="kept").adelete()
        if not was_cut:
            assert steps
            return
    pytest.fail("it never ends")


async def test_a_timeout_in_a_transaction() -> None:
    """The cut is not hidden by an error of the driver, and what cleans up can use the database."""

    def slowly() -> int:
        try:
            with transaction.atomic(), connection.cursor() as cursor:
                Group.objects.create(name="lost")
                cursor.execute("select pg_sleep(600)" if ENGINE == "postgresql" else "select sleep(600)")
        finally:
            Group.objects.create(name="cleaned")
        return 0

    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.2):
            await run_sync(slowly)
    assert await names() == ["cleaned"]


async def test_a_wait_for_a_connection_can_be_cut(small_pool: None) -> None:
    """The place of the one that leaves is not lost, and the connection goes to the next."""
    other = Group.objects.using("other")
    async with atomic("other"):
        waiting = [asyncio.create_task(other.acount(), context=Context()) for _ in range(3)]
        await asyncio.sleep(0)
        waiting[0].cancel()
        waiting[1].cancel()
    done = await asyncio.gather(*waiting, return_exceptions=True)
    assert [type(one) for one in done] == [asyncio.CancelledError, asyncio.CancelledError, int]
    assert await other.acount() == 0


# connections that die


def kill(alias: str) -> None:
    """The server closes a connection, as when it restarts: that of the task for this database."""
    with connections[alias].cursor() as cursor:
        cursor.execute(NUMBER)
        [number] = cursor.fetchone()
    with connections["other" if alias == "default" else "default"].cursor() as cursor:
        cursor.execute(KILL.format(number))


@pytest.mark.parametrize("query", range(4))
async def test_a_connection_that_dies_in_a_transaction(query: int) -> None:
    """The error is one that Django knows, nothing is written, and the next request has another connection."""

    async def write() -> None:
        async with atomic():
            for number in range(3):
                if number == query:
                    await run_sync(kill, "default")
                await Group.objects.acreate(name=f"g{number}")
            if query == 3:
                await run_sync(kill, "default")

    with pytest.raises((OperationalError, InterfaceError)):
        await write()
    assert await names() == []


async def test_a_connection_that_dies_while_it_is_read() -> None:
    await Group.objects.abulk_create([Group(name=f"g{number:03}") for number in range(300)])

    async def read() -> None:
        async with atomic():
            async for _group in Group.objects.aiterator(chunk_size=10):
                await run_sync(kill, "default")

    if ENGINE == "postgresql":  # MySQL sends all the rows at once
        with pytest.raises(DatabaseError):
            await read()
    assert await Group.objects.acount() == 300


async def test_health_checks_replace_a_dead_connection() -> None:
    """`CONN_HEALTH_CHECKS` is on for this database: nobody sees that the server closed it."""

    await run_sync(kill, "other")
    assert await Group.objects.using("other").acount() == 0


# the pool


async def test_an_empty_pool_is_an_error_that_django_knows(small_pool: None) -> None:
    async with atomic("other"):
        with pytest.raises(OperationalError, match="(?i)timeout"):
            await asyncio.create_task(Group.objects.using("other").acount(), context=Context())
    assert await Group.objects.using("other").acount() == 0


async def test_first_queries_at_once_share_a_pool() -> None:
    await close_pools()
    await asyncio.gather(*[Group.objects.acount() for _ in range(30)])
    pools = pools_in_use()
    assert pools
    [(_, pool)] = pools
    assert pool.checkedin() <= pool.size() == 5


async def test_pools_closed_while_they_are_used() -> None:
    """What is in progress ends, and its connection is closed after."""

    def real() -> Any:
        connection.ensure_connection()
        return connection.connection

    async with atomic():
        used = await run_sync(real)
        await Group.objects.acreate(name="a")
        await asyncio.create_task(close_pools(), context=Context())
        await Group.objects.acreate(name="b")
        assert not used.closed
    assert used.closed
    assert await names() == ["a", "b"]


async def test_an_event_loop_that_ends_in_a_transaction() -> None:
    """A server that stops: the tasks are cancelled, nothing is written, and no connection is left."""
    before = len(_pools)

    async def write(started: asyncio.Event) -> None:
        async with atomic():
            await Group.objects.acreate(name="a")
            started.set()
            await asyncio.Event().wait()

    async def stop() -> None:
        started = asyncio.Event()
        tasks.append(asyncio.create_task(write(started)))
        await started.wait()

    tasks: list[Any] = []
    await asyncio.to_thread(asyncio.run, stop())
    assert tasks[0].cancelled() and len(_pools) == before
    assert await names() == []


# sync code


@pytest.mark.parametrize("error", [KeyboardInterrupt, SystemExit, GeneratorExit])
async def test_a_program_that_is_stopped_in_sync_code(error: type[BaseException]) -> None:
    def stop() -> None:
        with transaction.atomic():
            Group.objects.create(name="a")
            raise error

    with pytest.raises(error):
        await run_sync(stop)
    assert await names() == []


async def test_context_variables_go_both_ways() -> None:
    seen: ContextVar[str] = ContextVar("seen", default="")

    def change() -> str:
        before = seen.get()
        Group.objects.count()
        seen.set("in sync code")
        return before

    seen.set("before")
    assert await run_sync(change) == "before"
    assert seen.get() == "in sync code"


# many at once


async def total() -> int:
    return int((await Account.objects.aaggregate(total=Sum("balance")))["total"])


async def transfer(source: int, target: int, amount: int, is_wrong: bool) -> None:
    with suppress(KeyError):
        async with atomic():
            for key, change in sorted([(source, -amount), (target, amount)]):  # always in this order: no deadlock
                await Account.objects.filter(pk=key).aupdate(balance=F("balance") + change)
            if is_wrong:
                raise KeyError


@pytest.mark.parametrize("seed", range(5))
async def test_money_is_neither_made_nor_lost(seed: int, accounts: None) -> None:
    """Transfers between accounts, more than the pool has connections. Some fail before their end, others are cut."""
    chance = random.Random(seed)
    keys = [(await Account.objects.acreate()).pk for _ in range(4)]
    async with asyncio.TaskGroup() as tasks:
        for _ in range(60):
            source, target = chance.sample(keys, 2)
            work = partial(transfer, source, target, chance.randint(1, 50), chance.random() < 0.2)
            tasks.create_task(cut_after(chance.choice([*range(40), *[10**6] * 20]), work))
        for _ in range(5):
            assert await total() == 400
    assert await total() == 400


# readings by parts, which keep a connection


@pytest.mark.parametrize("end", ["finished", "dropped", "closed with the pools"])
async def test_a_reading_that_outlives_its_transaction(end: str, caplog: pytest.LogCaptureFixture) -> None:
    """The server has no such cursor any more: this is an error for the next part, and not for who only stops."""
    gc.collect()  # asyncpg logs an error for each connection that was cut as it was opened, once it is collected
    caplog.clear()
    await Group.objects.abulk_create([Group(name=f"g{number}") for number in range(5)])
    async with atomic():
        reading: Any = Group.objects.aiterator(chunk_size=1)
        await anext(reading)
    if end == "finished" and ENGINE == "postgresql":  # MySQL has sent all the rows
        with pytest.raises((InterfaceError, OperationalError), match="closed"):
            await anext(reading)
    elif end == "closed with the pools":
        await close_pools()
    await reading.aclose()
    del reading
    gc.collect()
    if pools := pools_in_use():
        await asyncio.gather(*pools.ending)
    assert await Group.objects.acount() == 5
    assert not caplog.messages


async def test_a_reading_that_stops_in_a_later_transaction() -> None:
    """Closing it must not break the transaction in progress."""

    def read() -> int:
        with transaction.atomic():
            reading: Any = iter(Group.objects.iterator(chunk_size=1))
            next(reading)
        with transaction.atomic():
            Group.objects.create(name="new")
            reading.close()
            return Group.objects.count()

    await Group.objects.abulk_create([Group(name=f"g{number}") for number in range(5)])
    assert await run_sync(read) == 6


async def test_copies_share_the_pool() -> None:
    def ask() -> int:
        copied = connection.copy()
        with copied.cursor() as cursor:
            cursor.execute(NUMBER)
            number = int(cursor.fetchone()[0])
        copied.close()
        return number

    assert len({await run_sync(ask) for _ in range(5)}) == 1
    pools = pools_in_use()
    assert pools and len(pools) == 1


@pytest.mark.parametrize("change", ["name", "options"])
async def test_a_copy_that_changes_has_a_pool_of_its_own(change: str) -> None:
    """The pool that it had used stays that of the connections with the settings of before."""

    def ask(used: Any) -> str:
        with used.cursor() as cursor:
            cursor.execute("select current_database()" if ENGINE == "postgresql" else "select database()")
            return str(cursor.fetchone()[0])

    def changed() -> str:
        copied = connection.copy()
        ask(copied)  # it makes the pool
        copied.close()
        if change == "name":
            copied.settings_dict["NAME"] = other
        else:
            copied.settings_dict["OPTIONS"]["pool"]["max_size"] = 1
        found = ask(copied)
        copied.close()
        return found

    async def held() -> str:
        async with atomic():  # each its own connection: the pool has to open some
            found = await run_sync(ask, connection)
            await asyncio.sleep(0.05)
            return found

    name, other = (connections[alias].settings_dict["NAME"] for alias in ("default", "other"))
    await close_pools()
    assert await run_sync(changed) == (other if change == "name" else name)
    assert await asyncio.gather(*(held() for _ in range(3))) == [name] * 3
    pools = pools_in_use()
    assert pools and len(pools) == 2


@pytest.mark.filterwarnings("ignore::pytest.PytestUnraisableExceptionWarning")
async def test_a_connection_that_nobody_closes() -> None:
    """A copy, as Django's documentation of threads tells to make: it is closed once it is collected."""

    def leave() -> int:
        with connection.copy().cursor() as cursor:
            cursor.execute(NUMBER)
            return int(cursor.fetchone()[0])

    sessions = "pg_stat_activity where pid" if ENGINE == "postgresql" else "information_schema.processlist where id"

    def is_open(number: int) -> bool:
        with connection.cursor() as cursor:
            cursor.execute(f"select count(*) from {sessions} = %s", [number])
            return bool(cursor.fetchone()[0])

    number = await run_sync(leave)
    gc.collect()
    async with asyncio.timeout(60):  # the server needs a moment to see it
        while await run_sync(is_open, number):
            await asyncio.sleep(0.02)
