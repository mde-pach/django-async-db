"""A Django project whose database is that of DATABASE: tests/test_engines.py runs these with each engine."""

import asyncio
import os
from collections.abc import AsyncIterator, Iterator
from importlib.util import find_spec
from typing import Any

import django
import pytest
import pytest_asyncio
from django.conf import settings
from psycopg import IsolationLevel

from tests.servers import address

ENGINES: dict[str, dict[str, Any]] = {
    "postgresql": {"ENGINE": "django_async_db.postgresql"},
    "mysql": {"ENGINE": "django_async_db.mysql"},
    # no driver to gain from: Django's threads, with the same interface
    "sqlite3": {"ENGINE": "django.db.backends.sqlite3", "OPTIONS": {"timeout": 20, "transaction_mode": "IMMEDIATE"}},
}


OTHER_OPTIONS = {"isolation_level": IsolationLevel.SERIALIZABLE, "server_side_binding": True}


def pytest_configure() -> None:
    name = os.environ["DATABASE"]
    database: dict[str, Any] = {**address(name), **ENGINES[name]}
    options: dict[str, Any] = {"pool": {"max_size": 5, "timeout": 60}}
    if name == "postgresql":
        options["driver"] = os.environ.get("DRIVER") or ("asyncpg" if find_spec("asyncpg") else "psycopg")
    if name != "sqlite3":
        database["OPTIONS"] = options
    other = {**database, "TEST": {"NAME": f"{database['TEST']['NAME']}_other"}, "CONN_HEALTH_CHECKS": True}
    if name == "postgresql":
        other["OPTIONS"] = {**OTHER_OPTIONS, **database["OPTIONS"]}
    settings.configure(
        DATABASES={"default": database, "other": other},
        INSTALLED_APPS=[
            "django_async_db",
            "django.contrib.contenttypes",
            "django.contrib.auth",
            *(["django.contrib.postgres"] if name == "postgresql" else []),
        ],
        USE_TZ=True,
        DEFAULT_AUTO_FIELD="django.db.models.BigAutoField",
    )
    django.setup()


@pytest.fixture(scope="session")
def databases() -> Iterator[None]:
    """Made and dropped by Django: PostgreSQL refuses to drop one that still has a connection."""
    from django.db import connections

    names = {alias: connections[alias].settings_dict["NAME"] for alias in connections}
    for alias in connections:
        # before Django 6.1, it reads all the tables otherwise, those of the tests too
        connections[alias].creation.create_test_db(verbosity=0, autoclobber=True, serialize=False)
    yield
    for alias in connections:
        connections[alias].creation.destroy_test_db(names[alias], verbosity=0)


@pytest.fixture(autouse=True)
def clean(databases: None) -> None:
    from django.contrib.auth.models import Group, User
    from django.db import connections

    for alias in connections:
        Group.objects.using(alias).all().delete()
        User.objects.using(alias).all().delete()
        connections[alias].close()


@pytest_asyncio.fixture(autouse=True)
async def nothing_is_left(clean: None) -> AsyncIterator[None]:
    """After each test: no connection that nobody gave back, and no task."""
    from django_async_db.pools import _pools

    yield
    # An `async for` that was left: the loop closes its generator in a task, which drops the cursor, whose end is another
    # task with our drivers. Each takes a turn of the loop, and it is in `ending` after the third.
    for _ in range(3):
        await asyncio.sleep(0)
    if pools := _pools.get(asyncio.get_running_loop()):
        await asyncio.gather(*pools.ending)
        assert not pools.streams
        assert [pool.checkedout() for _, pool in pools] == [0] * len(pools)
    assert asyncio.all_tasks() == {asyncio.current_task()}
