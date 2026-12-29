"""Async views, the same with Django's engines and with those of django-async-db, except for the transaction."""

import asyncio
import random

from asgiref.sync import sync_to_async
from django.apps import apps
from django.conf import settings
from django.db import connection, transaction
from django.db.models import F
from django.http import JsonResponse
from django.urls import path

from .models import Book, Sale

HAS_PACKAGE = apps.is_installed("django_async_db")
SLEEP = "select sleep(%s)" if settings.IS_MYSQL else "select pg_sleep(%s)"


def some_book() -> int:
    return random.randint(1, 1000)


async def row(request):
    book = await Book.objects.aget(pk=some_book())
    return JsonResponse({"id": book.pk, "title": book.title})


async def rows(request):
    first = some_book() % 900
    books = Book.objects.select_related("author").filter(pk__gt=first).order_by("pk")[:100]
    return JsonResponse({"books": [{"title": book.title, "author": book.author.name} async for book in books]})


if HAS_PACKAGE:
    from django_async_db import atomic, run_sync

    async def sell(pk: int) -> None:
        async with atomic():
            await Book.objects.filter(pk=pk).aupdate(sold=F("sold") + 1)
            await Sale.objects.acreate(book_id=pk)
else:
    # as Django's documentation says to do
    run_sync = lambda function, *args: sync_to_async(function)(*args)

    @sync_to_async
    def sell(pk: int) -> None:
        with transaction.atomic():
            Book.objects.filter(pk=pk).update(sold=F("sold") + 1)
            Sale.objects.create(book_id=pk)


async def write(request):
    await sell(some_book())
    return JsonResponse({"sold": True})


def slow_query(seconds: float) -> None:
    with connection.cursor() as cursor:
        cursor.execute(SLEEP, [seconds])
        cursor.fetchall()


async def slow(request):
    await run_sync(slow_query, 0.05)
    return JsonResponse({"waited": 50})


async def several(request):
    await asyncio.gather(*(run_sync(slow_query, 0.01) for _ in range(5)))
    return JsonResponse({"waited": "5 x 10"})


urlpatterns = [path(view.__name__, view) for view in (row, rows, write, slow, several)]
