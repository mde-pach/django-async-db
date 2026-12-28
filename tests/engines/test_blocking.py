"""The warning when sync code stops the event loop. The clocks are ours: no test depends on the speed of a machine."""

import asyncio
import threading
import time
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from django.conf import settings
from django.contrib.auth.models import Group
from django.db.models.signals import post_save

from django_async_db import blocking, run_sync
from django_async_db.bridge import wait as wait_for
from django_async_db.scopes import _has_drivers

if not _has_drivers():
    pytest.skip("nothing runs on the event loop", allow_module_level=True)

pytestmark = pytest.mark.asyncio

LIMIT = 0.004


class Clock:
    """Time passes when a test says it."""

    def __init__(self) -> None:
        self.now = 0.0
        self.worked = 0.0

    def passes(self, seconds: float, worked: float = 0) -> None:
        self.now += seconds
        self.worked += worked


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    fake = SimpleNamespace(perf_counter=lambda: clock.now, thread_time=lambda: clock.worked)
    monkeypatch.setattr(blocking, "time", fake)
    monkeypatch.setattr(blocking, "limit", 0.1)
    return clock


@pytest.fixture
def receivers() -> Iterator[Any]:
    added: list[Any] = []

    def connect(receiver: Any) -> None:
        added.append(receiver)
        post_save.connect(receiver, sender=Group)

    yield connect
    for receiver in added:
        post_save.disconnect(receiver, sender=Group)


async def test_code_that_waits(clock: Clock, caplog: pytest.LogCaptureFixture) -> None:
    def fetch() -> int:
        clock.passes(0.312, worked=0.002)
        return 5

    assert await run_sync(fetch) == 5
    [record] = caplog.records
    assert (record.name, record.levelname) == ("django_async_db", "WARNING")
    message = record.getMessage()
    assert "test_code_that_waits.<locals>.fetch, called at " in message
    assert f"{__file__}:" in message and " in test_code_that_waits, blocked the event loop for 312 ms" in message
    assert "It waited for something that is not a query" in message and "(processor time: 2 ms)" in message
    assert "sync_to_async" in message


async def test_code_that_calculates(clock: Clock, caplog: pytest.LogCaptureFixture) -> None:
    await run_sync(clock.passes, 0.2, worked=0.19)
    [message] = caplog.messages
    assert "Clock.passes" in message and "for 200 ms" in message
    assert "It calculated (processor time: 190 ms)" in message


async def test_what_is_short_is_not_told(clock: Clock, caplog: pytest.LogCaptureFixture) -> None:
    def many() -> None:
        for _ in range(5):  # each query lets the loop go
            clock.passes(0.09)
            Group.objects.count()

    await run_sync(many)
    assert not caplog.messages


async def test_the_time_of_the_queries_is_not_counted(clock: Clock, caplog: pytest.LogCaptureFixture) -> None:
    waiting = asyncio.Event()

    async def others() -> None:
        await waiting.wait()
        clock.passes(5)

    def ask() -> None:
        asyncio.get_running_loop().call_soon(waiting.set)
        Group.objects.count()

    other = asyncio.create_task(others())
    await run_sync(Group.objects.count)  # so that it is connected
    await asyncio.gather(run_sync(ask), other)
    assert not caplog.messages


async def test_the_save_of_a_project(clock: Clock, caplog: pytest.LogCaptureFixture, receivers: Any) -> None:
    receivers(lambda **_: clock.passes(0.5))
    await Group.objects.acreate(name="a")
    [message] = caplog.messages
    assert "QuerySet.create, called at " in message and " in test_the_save_of_a_project" in message


async def test_one_that_is_within_another_is_told_once(
    clock: Clock, caplog: pytest.LogCaptureFixture, receivers: Any
) -> None:
    async def receiver(**_: Any) -> None:
        await run_sync(clock.passes, 0.5)

    receivers(receiver)
    await Group.objects.acreate(name="a")
    [message] = caplog.messages
    assert "Clock.passes, called at " in message and " in receiver" in message


async def test_errors_and_cancellation_go_through(clock: Clock, caplog: pytest.LogCaptureFixture) -> None:
    def fail() -> None:
        clock.passes(1)
        raise KeyError("a")

    with pytest.raises(KeyError, match="a"):
        await run_sync(fail)
    assert len(caplog.messages) == 1

    started = asyncio.Event()

    async def wait() -> None:
        started.set()
        await asyncio.Event().wait()

    task = asyncio.create_task(run_sync(lambda: wait_for(wait())))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not blocking._steps


async def test_when_it_is_off(caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_: Any) -> None:
        raise AssertionError

    monkeypatch.setattr(blocking, "limit", None)
    monkeypatch.setattr(blocking, "measured", refuse)
    assert await run_sync(lambda: 1) == 1


@pytest.mark.parametrize(
    ("debug", "given", "limit"),
    [(True, {}, 0.1), (False, {}, None), (False, {"limit": 0.5}, 0.5), (True, {"limit": None}, None)],
)
async def test_the_setting(
    debug: bool, given: dict[str, Any], limit: float | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(blocking, "limit", None)
    monkeypatch.setattr(settings, "DEBUG", debug)
    if given:
        monkeypatch.setattr(settings, "ASYNC_DB_BLOCKING_LIMIT", given["limit"], raising=False)
    blocking.configure()
    assert blocking.limit == limit


def threads() -> list[threading.Thread]:
    return [thread for thread in threading.enumerate() if thread.name == blocking.__name__]


async def test_the_line_that_blocks(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """With one thread for two loops, which ends after them. The code is stuck until the thread has seen it."""
    seen = threading.Barrier(2)

    def stuck() -> None:
        step = blocking._steps[threading.get_ident()]
        while not step.line or time.perf_counter() - step.start <= LIMIT:
            time.sleep(0.001)

    async def main() -> None:
        await run_sync(stuck)
        await asyncio.to_thread(seen.wait)  # both loops are open
        assert len(threads()) == 1

    monkeypatch.setattr(blocking, "limit", LIMIT)
    monkeypatch.setattr(settings, "DEBUG", True)
    await asyncio.gather(*[asyncio.to_thread(asyncio.run, main()) for _ in range(2)])
    for thread in threads():
        thread.join()
    assert not blocking._loops
    assert len(caplog.messages) == 2
    for message in caplog.messages:
        assert f", at {__file__}:" in message and " in stuck (processor time" in message


async def test_without_debug_no_thread_looks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(blocking, "limit", 0.004)
    await run_sync(Group.objects.count)
    assert not threads()
