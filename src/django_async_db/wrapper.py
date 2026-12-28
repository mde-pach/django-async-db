"""
What the engines share: an async driver that Django uses as a sync one.

Django's `DatabaseWrapper` opens a connection with the driver, makes cursors with it, and closes it. SQLAlchemy has
adapters that give the methods of an async driver as sync ones, with the greenlets of `bridge.py`. `Bridged` makes the
wrapper of Django open those, from a pool, when it is made for async code. In sync code, it is that of Django: the same
class serves both, and sync views do not change.
"""

import asyncio
from typing import Any

from django.db.backends.base.base import BaseDatabaseWrapper
from sqlalchemy.exc import TimeoutError as PoolTimeout

from .bridge import bridged, is_bridged, is_cut, spawn
from .pools import Pool, pool_of
from .scopes import open_scope


class Proxy:
    """Added to an adapter: gives what Django reads of the driver, and works from a thread of the task."""

    def __init_subclass__(cls) -> None:
        for name in ("execute", "executemany", "nextset", "commit", "rollback", "autocommit", "cursor"):
            does = getattr(cls, name, None)
            if callable(does):
                setattr(cls, name, bridged(does))

    def __getattr__(self, name: str) -> Any:
        if name in ("_cursor", "_connection"):  # not there yet
            raise AttributeError(name)
        return getattr(self._cursor if hasattr(type(self), "_cursor") else self._connection, name)


class Bridged(BaseDatabaseWrapper):
    """Added to the `DatabaseWrapper` of Django: its connections are async when made for a task."""

    #: Whether the async driver of this engine is installed.
    has_driver = False
    #: the reading by parts that is in progress on its connection
    stream: "Streaming | None" = None
    Database: Any  # the module of the sync driver, with its errors

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        scope = open_scope()
        self.is_async = scope is not None and not scope.on_threads
        self.is_broken = False

    def load_driver(self) -> None:
        """Import its modules."""
        raise NotImplementedError

    def _dialect(self) -> Any:
        """SQLAlchemy's, which knows the driver."""
        raise NotImplementedError

    def _connect(self, dialect: Any) -> Any:
        raise NotImplementedError

    def _is_idle(self) -> bool:
        """Whether nothing is left of a transaction, without asking the database."""
        raise NotImplementedError

    @property
    def is_reusable(self) -> bool:
        return self.connection is None and not self.in_atomic_block and not self.closed_in_transaction

    def _make_pool(self) -> Pool:
        given = self.settings_dict["OPTIONS"].get("pool")
        options = given if isinstance(given, dict) else {}
        dialect = self._dialect()
        # another than `self`, which the pool would keep with its connection, even if nobody closed it
        maker = type(self)(self.settings_dict, self.alias)
        return Pool(
            lambda: maker._connect(dialect),
            dialect=dialect,
            pool_size=options.get("max_size", 20),
            max_overflow=0,
            timeout=options.get("timeout", 30),
            recycle=options.get("max_lifetime", 3600),
            pre_ping=self.settings_dict["CONN_HEALTH_CHECKS"],
            use_lifo=True,
            reset_on_return=None,  # see _close
        )

    @bridged
    def _acquire(self) -> Any:
        self.pools, self._pool = pool_of(self.settings_dict, self._make_pool)
        try:
            self._entry = self._pool.connect()
        except PoolTimeout as error:  # none was given back in time: an error that the code of a project can catch
            raise self.Database.OperationalError(str(error)) from error
        self.autocommit = True  # it is in no transaction, whatever became of the one before
        return self._entry.dbapi_connection

    def close_if_health_check_failed(self) -> None:
        if not self.is_async:  # the pool does it
            super().close_if_health_check_failed()

    def get_new_connection(self, conn_params: Any) -> Any:
        return self._acquire() if self.is_async else super().get_new_connection(conn_params)

    def set_autocommit(self, autocommit: bool, *args: Any, **kwargs: Any) -> None:
        if self.is_async and autocommit and not self.autocommit and is_cut():
            # The end of a transaction that was cut. Its connection is lost: Django would ask it something, whose error
            # would hide the cut, or open another only for this.
            self.is_broken = True
            self.autocommit = True
            self.close()
        else:
            super().set_autocommit(autocommit, *args, **kwargs)

    def _set_autocommit(self, autocommit: bool) -> None:
        django: Any = super()
        change = django._set_autocommit
        if not self.is_async or is_bridged():
            # one from the pool is often as it should be; some drivers have a method there
            if not self.is_async or getattr(self.connection, "autocommit", None) is not autocommit:
                change(autocommit)
        else:
            bridged(change)(autocommit)

    def _close(self) -> None:
        if self.is_async:
            self._release()
        else:
            django: Any = super()
            django._close()

    @bridged
    def _release(self) -> None:
        if self.connection is None:
            return
        is_clean = not (self.is_broken or self._pool.is_closed or self.stream) and self._is_idle()
        if self.stream:
            self.stream.forget()
        self.connection = None
        self.is_broken = False
        if is_clean:
            self._entry.close()
        else:
            # cut in the middle of something: another request must not get it, or nobody is there to close it
            self._entry.invalidate()


class Streaming:
    """
    A cursor on the server, which Django reads by parts for `iterator` and `aiterator`.

    Its connection is not given back after each part, as any other, but once the reading ends: at the last row, when the
    code stops before, or when the transaction it was opened in ends, as the server then closes it.
    """

    wrapper: Any
    #: Whether it lives longer than its transaction: it was opened outside of any.
    is_held: bool

    def start(self, wrapper: Any) -> None:
        self.wrapper = wrapper
        self.loop = asyncio.get_running_loop()
        self.is_held = not wrapper.in_atomic_block
        wrapper.stream = self
        self.pools = wrapper.pools
        self.pools.streams.add(self)

    def close_on_server(self) -> None:
        """Nothing if the server has closed it already: an error would break the transaction in progress."""
        raise NotImplementedError

    def close_here(self) -> None:
        """It cannot be read any more: its connection may be that of another request."""
        raise NotImplementedError

    def close(self) -> None:
        if self not in self.pools.streams:
            return
        if is_bridged():
            self.end()
        else:
            # `break` in an `async for`: Python drops the iterator wherever it wants
            self.loop.call_soon_threadsafe(self._end_later)

    def _end_later(self) -> None:
        task = self.loop.create_task(spawn(self.end))
        self.pools.ending.add(task)
        task.add_done_callback(self.pools.ending.discard)

    def end(self) -> None:
        if self not in self.pools.streams:
            return
        try:
            self.close_on_server()
        except self.wrapper.Database.Error:
            self.wrapper.is_broken = True  # it may still be there: nobody else gets this connection
        finally:
            self.forget()
            if not self.wrapper.in_atomic_block:
                self.wrapper.close()

    def forget(self) -> None:
        self.pools.streams.discard(self)
        if self.wrapper.stream is self:
            self.wrapper.stream = None
        self.close_here()
