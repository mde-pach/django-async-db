import asyncio
from collections.abc import AsyncIterator
from typing import Any

from asgiref.sync import sync_to_async
from django.core.cache import cache
from django.db import connection
from django.http import HttpRequest, HttpResponse, HttpResponseBase, StreamingHttpResponse
from django.urls import path

from django_async_db import atomic, run_sync

from . import middleware
from .models import Tag

#: The connections of `in_a_thread`.
used: list[Any] = []


async def a_query(request: HttpRequest) -> HttpResponseBase:
    return HttpResponse(await Tag.objects.acount())


async def in_a_thread(request: HttpRequest) -> HttpResponseBase:
    def ask() -> int:
        connection.ensure_connection()
        used.append(connection.connection)
        return Tag.objects.count()

    return HttpResponse(await sync_to_async(ask)())


async def with_a_cache(request: HttpRequest) -> HttpResponseBase:
    cache.set("a", 1)
    return HttpResponse(cache.get("a"))


async def in_parts(request: HttpRequest) -> HttpResponseBase:
    async def parts() -> AsyncIterator[str]:
        yield str(await Tag.objects.acount())

    return StreamingHttpResponse(parts())


async def create(request: HttpRequest) -> HttpResponseBase:
    await Tag.objects.acreate(name="made")
    async with atomic():
        await Tag.objects.acreate(name="made in a block")
    return HttpResponse(await Tag.objects.acount())


async def at_once(request: HttpRequest) -> HttpResponseBase:
    """How many of three queries ran at the same time."""
    connected = asyncio.gather(*(run_sync(_pid) for _ in range(3)))
    return HttpResponse(len({*await connected}))


def _pid() -> int:
    with connection.cursor() as cursor:
        cursor.execute("select pg_backend_pid() from pg_sleep(0.02)")
        return int(cursor.fetchone()[0])


def _who() -> str:
    return f"{getattr(middleware.user, 'name', '')} {middleware.stack.names[-1]}"


async def who(request: HttpRequest) -> HttpResponseBase:
    """What sync code finds, on the loop, in a thread, and in tasks, with other requests meanwhile."""
    found = {await run_sync(_who)}
    for _ in range(3):
        await Tag.objects.acount()
        found |= {
            await run_sync(_who),
            await sync_to_async(_who)(),
            *await asyncio.gather(run_sync(_who), run_sync(_who)),
        }
    return HttpResponse(f"{sorted(found)} {middleware.language.get()}")


def sync_who(request: HttpRequest) -> HttpResponseBase:
    return HttpResponse(_who())


async def fails(request: HttpRequest) -> HttpResponseBase:
    raise ValueError("in the view")


started = asyncio.Event()


async def waits(request: HttpRequest) -> HttpResponseBase:
    await Tag.objects.acreate(name="waits")
    started.set()
    await asyncio.Event().wait()
    raise AssertionError


VIEWS = (a_query, in_a_thread, with_a_cache, in_parts, create, at_once, who, sync_who, fails, waits)
urlpatterns = [path(view.__name__, view) for view in VIEWS]
