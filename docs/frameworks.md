# Using it with other frameworks

django-async-db works at the level of the database, so a framework built on Django needs no integration: install the
package, change the `ENGINE`, and its async endpoints use the async driver. This page shows the setup with
[Django Ninja](#django-ninja), [Django REST framework](#django-rest-framework) and [nanodjango](#nanodjango).

The examples use these models:

```py title="shop/models.py"
from django.db import models


class Author(models.Model):
    name = models.CharField(max_length=100, unique=True)


class Book(models.Model):
    title = models.CharField(max_length=100)
    author = models.ForeignKey(Author, models.CASCADE, related_name="books")
```

## Django Ninja

Django Ninja supports `async def` operations. Follow [Get started](index.md#get-started), then write them as usual:

```py title="shop/api.py"
from django_async_db import atomic
from ninja import Field, NinjaAPI, Schema

from .models import Author, Book

api = NinjaAPI()


class BookIn(Schema):
    title: str
    author: str


class BookOut(Schema):
    id: int
    title: str
    author: str = Field(alias="author.name")


@api.get("/books", response=list[BookOut])
async def list_books(request):
    return [book async for book in Book.objects.select_related("author").order_by("id")]


@api.post("/books", response=BookOut)
async def create_book(request, data: BookIn):
    async with atomic():
        author, _ = await Author.objects.aget_or_create(name=data.author)
        return await Book.objects.acreate(title=data.title, author=author)
```

```py title="shop/urls.py"
from django.urls import path

from .api import api

urlpatterns = [path("api/", api.urls)]
```

Two things to know, which come from Django and are the same without this package:

- Return a list, not a queryset: Ninja would read the queryset with synchronous code. With Ninja's `@paginate`, return the
  queryset: it reads each page with async code.
- Load the relations that the schema reads, with `select_related` or `prefetch_related`.

## Django REST framework

Django REST framework is synchronous: its views, serializers and permissions do not support `async def`. They work with
this package and do not change, but they use Django's synchronous driver, so there is nothing to gain for them.

For async views, add [adrf](https://github.com/em1208/adrf), which provides async versions of the views, viewsets and
serializers:

```console
pip install adrf
```

```py title="shop/api.py"
from adrf.serializers import ModelSerializer
from adrf.views import APIView
from django_async_db import atomic
from rest_framework import serializers
from rest_framework.response import Response

from .models import Author, Book


class BookSerializer(ModelSerializer):
    author = serializers.CharField(source="author.name")

    class Meta:
        model = Book
        fields = ["id", "title", "author"]


class BookList(APIView):
    async def get(self, request):
        books = [book async for book in Book.objects.select_related("author").order_by("id")]
        return Response(await BookSerializer(books, many=True).adata)

    async def post(self, request):
        serializer = BookSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        async with atomic():
            author, _ = await Author.objects.aget_or_create(name=serializer.validated_data["author"]["name"])
            book = await Book.objects.acreate(title=serializer.validated_data["title"], author=author)
        return Response(await BookSerializer(book).adata, status=201)
```

```py title="shop/urls.py"
from django.urls import path

from .api import BookList

urlpatterns = [path("api/books", BookList.as_view())]
```

## nanodjango

A nanodjango app takes its settings as arguments. Give it the app and the database:

```py title="shop.py"
from django.db import models
from django_async_db import atomic
from nanodjango import Django

app = Django(
    EXTRA_APPS=["django_async_db"],
    DATABASES={
        "default": {
            "ENGINE": "django_async_db.postgresql",
            "NAME": "mydatabase",
            # USER, PASSWORD, HOST... as usual
        }
    },
)


class Author(models.Model):
    name = models.CharField(max_length=100, unique=True)


class Book(models.Model):
    title = models.CharField(max_length=100)
    author = models.ForeignKey(Author, models.CASCADE, related_name="books")


@app.api.get("/books")
async def list_books(request):
    books = Book.objects.select_related("author").order_by("id")
    return [{"id": book.id, "title": book.title, "author": book.author.name} async for book in books]


@app.api.post("/books")
async def create_book(request, title: str, author: str):
    async with atomic():
        found, _ = await Author.objects.aget_or_create(name=author)
        book = await Book.objects.acreate(title=title, author=found)
    return {"id": book.id, "title": book.title, "author": author}
```

Run it as usual. Both commands start an ASGI server when the app has async views:

```console
nanodjango run shop.py     # development, creates and applies the migrations
nanodjango serve shop.py   # production
```
