import asyncio
import time

from django.db import IntegrityError
from django.db.models import Count
from django.http import HttpRequest, JsonResponse

from django_async_db import atomic, run_sync

from .models import Author, Book


async def books(request: HttpRequest) -> JsonResponse:
    """Django's async ORM, as in any project."""
    if request.method == "POST":
        try:
            async with atomic():  # both are saved, or none
                author, _ = await Author.objects.aget_or_create(name=request.POST["author"])
                await Book.objects.acreate(title=request.POST["title"], author=author)
        except IntegrityError:
            return JsonResponse({"error": "this book exists"}, status=409)
    found = Book.objects.select_related("author").order_by("title")
    return JsonResponse({"books": [{"title": book.title, "author": book.author.name} async for book in found]})


async def counts(request: HttpRequest) -> JsonResponse:
    """Two queries at the same time, each with its own connection."""
    authors, books = await asyncio.gather(Author.objects.acount(), Book.objects.acount())
    return JsonResponse({"authors": authors, "books": books})


def _best_authors() -> list[str]:
    ranked = Author.objects.annotate(count=Count("books")).order_by("-count", "name")
    return [f"{name}: {count}" for name, count in ranked.values_list("name", "count")[:3]]


async def best(request: HttpRequest) -> JsonResponse:
    """Sync code that uses the ORM, from an async view."""
    return JsonResponse({"best": await run_sync(_best_authors)})


def best_sync(request: HttpRequest) -> JsonResponse:
    """A sync view: nothing changes for it."""
    return JsonResponse({"best": _best_authors()})


def _slow() -> int:
    time.sleep(0.3)  # stands for an HTTP call
    return Book.objects.count()


async def slow(request: HttpRequest) -> JsonResponse:
    """What not to do: see the warning in the terminal."""
    return JsonResponse({"books": await run_sync(_slow)})
