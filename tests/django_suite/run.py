"""
Run Django's own tests on the async drivers.

    DATABASE=postgresql DRIVER=asyncpg python -m tests.django_suite.run path/of/django/tests queries transactions

SQLAlchemy tests its async drivers like this: the whole run is one sync function, called on an event loop. So each query
of each test, of its fixtures and of the migrations goes through the async driver, though the tests know nothing of it.
"""

import asyncio
import gc
import os
import runpy
import sys
from pathlib import Path
from typing import Any

import django
from django.db import connections
from django.db.backends.base.creation import BaseDatabaseCreation

from django_async_db import close_pools, install
from django_async_db.bridge import spawn, task_loop, wait
from django_async_db.scopes import Scope, current

from .expected import FAILURES, SKIPS


async def run(folder: Path, modules: list[str]) -> None:
    setup = django.setup

    def setup_and_install(set_prefix: bool = True) -> None:
        setup(set_prefix)
        install()
        for alias in connections:
            used: Any = connections[alias]
            assert used.is_async
            features = used.features
            features.django_test_expected_failures = FAILURES[os.environ["DRIVER"]]
            features.django_test_skips = {**features.django_test_skips, **SKIPS}

    destroy: Any = BaseDatabaseCreation.destroy_test_db

    def close_and_destroy(*args: Any, **options: Any) -> None:
        # A database that still has a connection cannot be dropped. Some tests drop a copy of a connection without closing
        # it: a sync driver then does.
        wait(close_pools())
        gc.collect()
        destroy(*args, **options)

    library: Any = django
    library.setup = setup_and_install
    creation: Any = BaseDatabaseCreation
    creation.destroy_test_db = close_and_destroy
    sys.path[:0] = [str(folder)]
    sys.argv = ["runtests.py", "--settings=tests.django_suite.settings", "--parallel=1", "--noinput", *modules]
    current.set(Scope())  # what `run_sync` does, for all of the run: Django is not ready for it yet
    task_loop.set(asyncio.get_running_loop())
    await spawn(runpy.run_path, str(folder / "runtests.py"), run_name="__main__")


if __name__ == "__main__":
    folder = Path(sys.argv[1]).resolve()
    sys.path[:0] = [os.getcwd()]
    os.chdir(folder)
    asyncio.run(
        run(
            folder,
            sys.argv[2:]
            or [models.parent.name for models in folder.glob("*/models*") if models.parent.name != "gis_tests"],
        )
    )
