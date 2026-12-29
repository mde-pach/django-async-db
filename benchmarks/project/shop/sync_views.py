"""The same in sync views, for a server with threads."""

from django.db import transaction
from django.db.models import F
from django.http import JsonResponse
from django.urls import path

from .async_views import slow_query, some_book
from .models import Book, Sale


def row(request):
    book = Book.objects.get(pk=some_book())
    return JsonResponse({"id": book.pk, "title": book.title})


def rows(request):
    first = some_book() % 900
    books = Book.objects.select_related("author").filter(pk__gt=first).order_by("pk")[:100]
    return JsonResponse({"books": [{"title": book.title, "author": book.author.name} for book in books]})


def write(request):
    pk = some_book()
    with transaction.atomic():
        Book.objects.filter(pk=pk).update(sold=F("sold") + 1)
        Sale.objects.create(book_id=pk)
    return JsonResponse({"sold": True})


def slow(request):
    slow_query(0.05)
    return JsonResponse({"waited": 50})


def several(request):
    for _ in range(5):
        slow_query(0.01)
    return JsonResponse({"waited": "5 x 10"})


urlpatterns = [path(view.__name__, view) for view in (row, rows, write, slow, several)]
