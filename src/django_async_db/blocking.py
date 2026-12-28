"""
A warning when sync code stops the event loop.

An event loop does one thing at a time. The sync code that we run on it, `run_sync(function)` or the `save()` that
`asave()` calls, lets it go during its queries only. If it does something else that is slow, such as an HTTP call, no
other request is answered meanwhile. Nothing fails, so nobody sees it: this says it.

How: all of that code goes through `spawn`, in `bridge.py`. It runs in steps: a query ends one, its answer starts the
next. We take the time before and after each step, and log a warning when one is longer than the limit. The time that
the processor spent tells a calculation from a wait. The line that called the code is found when we warn, by looking at
who waits for it.

The line that blocks can only be seen while it blocks. In development (`DEBUG`), a thread looks a few times within the
limit at what the event loops are doing. There is one for all of them, and it ends once they are closed.

What it costs: two readings of two clocks for each step, a few microseconds for a query. When it is off, `spawn` does
not come here at all.
"""

import logging
import os
import sys
import threading
import time
from asyncio import AbstractEventLoop, get_running_loop
from collections.abc import Callable, Coroutine, Generator
from functools import partial
from inspect import unwrap
from types import FrameType
from typing import Any, TypeVar

from django.conf import settings

T = TypeVar("T")

logger = logging.getLogger(__package__)

#: Seconds that a step may take, from the setting ASYNC_DB_BLOCKING_LIMIT. None when nothing is measured.
limit: float | None = None

_OURS = os.path.dirname(__file__) + os.sep
_PYTHON = os.path.dirname(os.__file__) + os.sep


def configure() -> None:
    """Read the setting: 100 ms by default in development, and nothing in production."""
    global limit
    limit = getattr(settings, "ASYNC_DB_BLOCKING_LIMIT", 0.1 if settings.DEBUG else None) or None


class _Step:
    """What a thread does between two moments when its event loop is free."""

    __slots__ = ("is_told", "line", "start", "worked")

    def __init__(self) -> None:
        self.is_told = False
        self.line = ""
        self.worked = time.thread_time()
        self.start = time.perf_counter()


#: The step of each thread that is in one.
_steps: dict[int, _Step] = {}


class _Measured:
    """Runs a coroutine as `await` does, and measures each of its steps."""

    def __init__(self, running: Coroutine[Any, Any, Any], function: Callable[..., Any], most: float) -> None:
        self.running = running
        self.function = function
        self.most = most

    def __await__(self) -> Generator[Any, Any, Any]:
        advance: Callable[[], Any] = partial(self.running.send, None)
        while True:
            try:
                awaited = self._step(advance)
            except StopIteration as end:
                return end.value
            try:
                answer = yield awaited
            except BaseException as error:  # noqa: BLE001 - all of them are for the code that waits
                advance = partial(self.running.throw, error)
            else:
                advance = partial(self.running.send, answer)

    def _step(self, advance: Callable[[], Any]) -> Any:
        thread = threading.get_ident()
        outer = _steps.get(thread)  # the async receiver of a signal can call sync code again
        step = _steps[thread] = _Step()
        try:
            return advance()
        finally:
            lasted = time.perf_counter() - step.start
            if outer is None:
                del _steps[thread]
            else:
                _steps[thread] = outer
            if lasted > self.most and not step.is_told:
                step.is_told = True
                logger.warning(_text(self.function, step, lasted, time.thread_time() - step.worked))
            if outer and step.is_told:
                outer.is_told = True  # it was as long, for the same reason


async def measured(running: Coroutine[Any, Any, T], function: Callable[..., T], most: float) -> T:
    if settings.DEBUG:
        _follow(get_running_loop(), most)
    result: T = await _Measured(running, function, most)
    return result


def _text(function: Any, step: _Step, lasted: float, worked: float) -> str:
    while isinstance(function := unwrap(function), partial):
        function = function.func
    name = f"{function.__module__}.{function.__qualname__}" if hasattr(function, "__qualname__") else repr(function)
    caller = _line_of(sys._getframe(2))  # above `_step`
    if worked < lasted / 2:
        reason = "It waited for something that is not a query, such as an HTTP call, a file or a sleep"
    else:
        reason = "It calculated"
    return (
        f"{name}{caller and f', called at {caller},'} blocked the event loop for {lasted * 1000:.0f} ms: no other "
        f"request was answered meanwhile. {reason}{step.line and f', at {step.line}'} "
        f"(processor time: {worked * 1000:.0f} ms). Call it, or its slow part, with sync_to_async, which takes a thread."
    )


def _line_of(frame: FrameType | None) -> str:
    """The line of the project that is running, or that called what is, up to the start of the step."""
    while frame and frame.f_code is not _Measured._step.__code__:
        path = frame.f_code.co_filename
        is_library = path.startswith(("<", _OURS)) or "site-packages" in path or "dist-packages" in path
        if not (is_library or path.startswith(_PYTHON)):
            return f"{path}:{frame.f_lineno} in {frame.f_code.co_name}"
        frame = frame.f_back
    return ""


#: Those whose steps a thread looks at. It runs as long as there is one.
_loops: set[AbstractEventLoop] = set()
_lock = threading.Lock()


def _follow(loop: AbstractEventLoop, most: float) -> None:
    if loop in _loops:
        return
    with _lock:
        if not _loops:
            threading.Thread(target=_look, args=(most,), name=f"{__name__}", daemon=True).start()
        _loops.add(loop)


def _look(most: float) -> None:
    while _are_open():
        now = time.perf_counter()
        for thread, step in [*_steps.items()]:
            if now - step.start > most / 2:
                step.line = _line_of(sys._current_frames().get(thread)) or step.line
        time.sleep(most / 4)  # so that a step longer than the limit is always seen


def _are_open() -> bool:
    with _lock:
        _loops.difference_update([loop for loop in _loops if loop.is_closed()])
        return bool(_loops)
