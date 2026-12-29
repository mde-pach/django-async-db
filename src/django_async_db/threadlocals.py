"""
The `threading.local` data of a request stays that of the request, when its sync code has no thread.

What Django does: all the sync code of an async request runs in one thread, that no other request has. So code may keep
something for the time of a request in a `threading.local`, such as the current user, and `save()` finds it there.

The problem: on the event loop, all requests share one thread. One would see the user of another.

Ours: each request has its own content for these objects. It is put in place before each step of its sync code on the
event loop, and taken away after it. The same is done in the threads of the request, so what a middleware keeps is found
by a sync view. A step is what runs between two moments when the event loop is free: no other request runs meanwhile.

All these objects have to be known, without a list of libraries. `gc` finds those that exist when we are installed. For
the next ones, `threading.local` is replaced by a subclass of it that tells us, as are the names that other modules
already have for it. Those of asyncio and asgiref are left alone: they are about the thread itself.

What it costs: nothing as long as there is no such object, which is so with Django alone. Otherwise, about a microsecond
for each step and object.
"""

import _thread
import copy
import gc
import sys
import threading
from collections.abc import Callable, Coroutine, Generator
from contextlib import nullcontext
from functools import partial
from typing import Any, TypeVar
from weakref import WeakKeyDictionary, ref

from asgiref.local import Local
from asgiref.sync import SyncToAsync

T = TypeVar("T")

_Plain: Any = _thread._local
_KEPT = "_django_async_db_locals"

#: The objects, in a tuple that is replaced and not changed: threads read it at any time.
_known: tuple[ref[Any], ...] = ()
_lock = threading.RLock()  # the end of an object, in `_forget`, can come at any moment
#: What the objects of a class with an `__init__` hold in a new thread.
_first: WeakKeyDictionary[Any, dict[str, Any]] = WeakKeyDictionary()
_active = _Plain()


def _know(local: Any) -> None:
    global _known
    with _lock:
        _known = (*_known, ref(local, _forget))


def _forget(gone: ref[Any]) -> None:
    global _known
    with _lock:
        _known = tuple(one for one in _known if one is not gone)


def _new(local: Any) -> dict[str, Any]:
    """What the object holds in a new thread: something only if its class has an `__init__`."""
    if type(local).__init__ is object.__init__:
        return {}
    if local not in _first:
        # only Python has what it was made with, so a thread is made to see
        found: list[dict[str, Any]] = [{}]
        asking = threading.Thread(target=lambda: found.append(dict(vars(local))))
        asking.start()
        asking.join()
        _first[local] = found[-1]
    return {name: _copied(value) for name, value in _first[local].items()}


def _copied(value: Any) -> Any:
    try:
        return copy.deepcopy(value)
    except Exception:  # noqa: BLE001 - it may raise anything, for a lock for instance
        return value


class _Kept:
    """What a request keeps. As a context: the objects hold it, then what they held before."""

    def __init__(self) -> None:
        self.contents: WeakKeyDictionary[Any, dict[str, Any]] = WeakKeyDictionary()

    def __enter__(self) -> None:
        places = _active.__dict__.setdefault("places", [])
        if places and places[-1][0] is self:  # code of the request called by its own code
            places.append((self, None))
            return
        used: list[list[Any]] = []
        for known in _known:
            if (local := known()) is not None:
                before = dict(vars(local))
                mine = self.contents.get(local)
                mine = _new(local) if mine is None else mine
                _hold(local, mine)
                used.append([local, before, mine])
        places.append((self, used))

    def __exit__(self, *_: object) -> None:
        if _active.places[-1][1] is not None:
            self.save()
        _, used = _active.places.pop()
        for local, before, _mine in used or ():
            _hold(local, before)

    def save(self) -> None:
        """Take note of what the objects hold now."""
        used = next(used for kept, used in reversed(_active.places) if used is not None)
        for one in used:
            local, _, mine = one
            now = dict(vars(local))
            # if it is the same, another thread or task of the request may have changed it meanwhile
            if (
                local not in self.contents
                or now.keys() != mine.keys()
                or any(now[name] is not mine[name] for name in now)
            ):
                self.contents[local] = one[2] = now
        placed = {id(local) for local, *_ in used}
        for known in _known:  # made meanwhile
            if (local := known()) is not None and id(local) not in placed:
                self.contents[local] = now = dict(vars(local))
                used.append([local, {}, now])


def _hold(local: Any, content: dict[str, Any]) -> None:
    held = vars(local)
    held.clear()
    held.update(content)


def _of_request() -> _Kept | None:
    """What stands for the thread of this request, as asgiref sees it. None outside of one."""
    request = SyncToAsync.thread_sensitive_context.get(None)
    if request is None:
        return None
    kept: _Kept = vars(request).setdefault(_KEPT, _Kept())
    return kept


class _Steps:
    """Runs a coroutine as `await` does, with what the request keeps in place during each step."""

    def __init__(self, running: Coroutine[Any, Any, Any], kept: _Kept) -> None:
        self.running, self.kept = running, kept

    def __await__(self) -> Generator[Any, Any, Any]:
        advance: Callable[[], Any] = partial(self.running.send, None)
        while True:
            try:
                with self.kept:
                    awaited = advance()
            except StopIteration as end:
                return end.value
            try:
                answer = yield awaited
            except BaseException as error:  # noqa: BLE001 - all of them are for the code that waits
                advance = partial(self.running.throw, error)
            else:
                advance = partial(self.running.send, answer)


async def _separate(running: Coroutine[Any, Any, T], kept: _Kept) -> T:
    result: T = await _Steps(running, kept)
    return result


def separate(running: Coroutine[Any, Any, T]) -> Coroutine[Any, Any, T]:
    """The same coroutine, of bridged code, for which the content of these objects is that of its request."""
    kept = _of_request() if _known else None
    return running if kept is None else _separate(running, kept)


def shared() -> Any:
    """A context for a thread of the request that waits for async code, which may need what it keeps."""
    places = getattr(_active, "places", None)
    return _Shared(places[-1][0]) if places else nullcontext()


class _Shared:
    def __init__(self, kept: _Kept) -> None:
        self.kept, self.places = kept, _active.places

    def __enter__(self) -> None:
        self.count = len(self.places)
        while self.places:
            self.kept.__exit__()

    def __exit__(self, *_: object) -> None:
        for _again in range(self.count):
            self.kept.__enter__()


_is_installed = False


def install() -> None:
    global _is_installed
    if _is_installed:
        return
    # `type`, as `isinstance` would make a lazy object of Django look at what it stands for
    of_threads = {id(getattr(one, "_storage", None)) for one in gc.get_objects() if issubclass(type(one), Local)}
    of_threads |= {id(SyncToAsync.threadlocal), id(_active)}
    for one in gc.get_objects():
        if issubclass(type(one), _Plain) and id(one) not in of_threads and not _is_internal(type(one).__module__):
            _know(one)

    class local(_Plain):  # type: ignore[misc]
        def __new__(cls, /, *args: Any, **kwargs: Any) -> Any:
            made = super().__new__(cls, *args, **kwargs)
            if not _is_internal(sys._getframe(1).f_globals.get("__name__", "")):
                _know(made)
            return made

    local.__module__, local.__qualname__ = "threading", "local"

    def new(cls: Any, /, *args: Any, **kwargs: Any) -> Any:
        made = _Plain.__new__(cls, *args, **kwargs)
        _know(made)
        return made

    for subclass in _Plain.__subclasses__():
        if subclass is not local and not _is_internal(subclass.__module__) and "__new__" not in vars(subclass):
            subclass.__new__ = new
    for module in [*sys.modules.values()]:
        if not _is_internal(getattr(module, "__name__", "")):
            for name, value in [*getattr(module, "__dict__", {}).items()]:
                if value is _Plain:
                    setattr(module, name, local)

    handle: Any = SyncToAsync.thread_handler

    def thread_handler(self: Any, loop: Any, error: Any, tasks: Any, run: Any, function: Any) -> Any:
        """`SyncToAsync.thread_handler`: the thread of a request holds what the request keeps."""

        def in_place() -> Any:
            kept = _of_request() if _known and self._thread_sensitive else None
            with kept or nullcontext():
                return function()

        return handle(self, loop, error, tasks, run, in_place)

    called = SyncToAsync.__call__

    async def call(self: Any, *args: Any, **kwargs: Any) -> Any:
        """`SyncToAsync.__call__`: its thread starts before the end of the step that asks for it."""
        if places := getattr(_active, "places", None):
            places[-1][0].save()
        return await called(self, *args, **kwargs)

    bridge: Any = SyncToAsync
    bridge.__call__ = call
    bridge.thread_handler = thread_handler
    _is_installed = True


def _is_internal(module: str) -> bool:
    return module.partition(".")[0] in ("_thread", "asgiref", "asyncio", "concurrent", __package__)
