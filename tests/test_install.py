"""What a framework on top uses: `install`, `on_threads`, `close_pools`. No server is needed."""

from typing import Any

import pytest

from .servers import probe, server

START = """
import asyncio
import threading

import django
from django.conf import settings

settings.configure(INSTALLED_APPS=<apps>, DATABASES=<databases>)
django.setup()

from django.db import connection

from django_async_db import atomic, close_pools, install, on_threads, run_sync

if "django_async_db" not in settings.INSTALLED_APPS:
    install()
    install()


def ask():
    with connection.cursor() as cursor:
        cursor.execute("select 1")
        return cursor.fetchone()[0], threading.current_thread() is threading.main_thread()
"""
LITE = {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}


def started(databases: dict[str, dict[str, Any]], apps: tuple[str, ...] = ()) -> str:
    return START.replace("<apps>", repr(apps)).replace("<databases>", repr(databases))


def of(engine: str) -> dict[str, str]:
    user, _, place = server(engine)[engine.upper()].partition("@")
    host, _, port = place.partition(":")
    return {
        "ENGINE": f"django_async_db.{engine}",
        "NAME": "postgres" if engine == "postgresql" else "mysql",
        "USER": user,
        "HOST": host,
        "PORT": port,
    }


@pytest.mark.parametrize("apps", [(), ("django_async_db",)], ids=["install", "INSTALLED_APPS"])
@pytest.mark.parametrize("engine", ["postgresql", "mysql"])
def test_it_is_on(engine: str, apps: tuple[str, ...]) -> None:
    code = """
async def main():
    async with atomic():
        return on_threads(), await run_sync(ask)

result = asyncio.run(main())
"""
    assert probe(started({"default": of(engine)}, apps) + code, env={}) == [False, [1, True]]


def test_pools_can_be_closed_before_the_end() -> None:
    code = """
def real():
    connection.ensure_connection()
    return connection.connection

async def main():
    first, again = await run_sync(real), await run_sync(real)
    await close_pools()
    return first is again, first.closed, (await run_sync(real)) is first, await run_sync(ask)

result = asyncio.run(main())
"""
    assert probe(started({"default": of("postgresql")}) + code, env={}) == [True, True, False, [1, True]]


@pytest.mark.parametrize(
    "databases",
    [{"default": LITE}, {"default": LITE, "other": {"ENGINE": "django_async_db.postgresql", "NAME": "unused"}}],
    ids=["alone", "next to PostgreSQL"],
)
def test_a_database_without_an_async_driver_has_threads(databases: dict[str, dict[str, Any]]) -> None:
    code = """
async def main():
    async with atomic():
        return on_threads(), await run_sync(ask)

result = asyncio.run(main())
"""
    assert probe(started(databases) + code, env={}) == [True, [1, False]]


def test_a_driver_that_does_not_exist_is_told_at_the_start() -> None:
    database = {"ENGINE": "django_async_db.postgresql", "NAME": "unused", "OPTIONS": {"driver": "pg8000"}}
    with pytest.raises(AssertionError, match="'pg8000' is not one of asyncpg, psycopg"):
        probe(started({"default": database}), env={})
