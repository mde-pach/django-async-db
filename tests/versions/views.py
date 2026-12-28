from collections.abc import AsyncIterator
from typing import Any

from asgiref.sync import sync_to_async
from django.core.cache import cache
from django.db import connection
from django.http import HttpRequest, HttpResponse, HttpResponseBase, StreamingHttpResponse
from django.urls import path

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


urlpatterns = [path(view.__name__, view) for view in (a_query, in_a_thread, with_a_cache, in_parts)]
