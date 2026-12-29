# django-async-db

[![CI](https://github.com/mde-pach/django-async-db/actions/workflows/ci.yml/badge.svg)](https://github.com/mde-pach/django-async-db/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%20to%203.15-blue)
![OS](https://img.shields.io/badge/os-linux%20%7C%20macos-blue)
![License](https://img.shields.io/github/license/mde-pach/django-async-db)
![Django](https://img.shields.io/badge/django-5.2%20to%206.1-0c4b33)

**Async database backends for Django.** django-async-db runs the Django ORM on native asyncio drivers: asyncpg or
psycopg 3 for PostgreSQL, and aiomysql for MySQL and MariaDB.

**Documentation**: <https://mde-pach.github.io/django-async-db/>

## Why

Django has async views and an async ORM API (`aget()`, `acreate()`, `async for`), but its database backends are
synchronous. Each async query is handed to a worker thread, which blocks until the database answers, and there is no
async version of `transaction.atomic()`.

django-async-db replaces the database backend, so that async queries are awaited on the event loop. It keeps Django's
ORM: models, migrations, querysets, the admin and synchronous views work as before.

## Features

- Django's async ORM API on asyncpg, psycopg 3 or aiomysql, without worker threads
- Async transactions: `async with atomic()`, with savepoints, `durable` and `on_commit`
- A connection pool for async code
- Concurrent queries with `asyncio.gather()`
- Server-side cursors with `aiterator()`
- A warning in development when synchronous code blocks the event loop
- Type hints

## Requirements

- Python 3.11 or later
- Django 5.2 to 6.1
- PostgreSQL, MySQL or MariaDB
- An ASGI server, such as Uvicorn, Hypercorn or Daphne

## Installation

Install the package with the driver for your database:

```console
pip install "django-async-db[asyncpg]"   # PostgreSQL, with asyncpg
pip install "django-async-db[psycopg]"   # PostgreSQL, with psycopg 3
pip install "django-async-db[mysql]"     # MySQL and MariaDB, with aiomysql
```

Add the app and change the database engine in your settings:

```py
INSTALLED_APPS = [
    "django_async_db",
    # ...
]

DATABASES = {
    "default": {
        "ENGINE": "django_async_db.postgresql",  # or "django_async_db.mysql"
        "NAME": "mydatabase",
        # USER, PASSWORD, HOST... as usual
    }
}
```

## Usage

Write async views with Django's own ORM methods:

```py
from django.http import JsonResponse

from .models import Book


async def book_list(request):
    books = Book.objects.select_related("author").order_by("title")
    return JsonResponse({"books": [f"{book.title}, {book.author.name}" async for book in books]})
```

### Transactions

Use `atomic` from this package in async code. It accepts the same arguments as Django's:

```py
from django_async_db import atomic


async def create_book(title, author_name):
    async with atomic():
        author, _ = await Author.objects.aget_or_create(name=author_name)
        return await Book.objects.acreate(title=title, author=author)
```

In synchronous code, keep using `django.db.transaction.atomic`.

### Calling synchronous code

Django does not allow a synchronous function to run queries directly from async code. If you cannot rewrite the function
with the async API, call it with `run_sync()`:

```py
from django_async_db import run_sync

total = await run_sync(compute_total, order)
```

The function runs on the event loop, and other requests are served while it waits for the database. For functions that
wait for something else, such as an HTTP API, or that do heavy computation, use asgiref's `sync_to_async()`.

### With other frameworks

It works with [Django Ninja](https://mde-pach.github.io/django-async-db/frameworks/#django-ninja),
[adrf](https://mde-pach.github.io/django-async-db/frameworks/#adrf) (async Django REST framework) and
[nanodjango](https://mde-pach.github.io/django-async-db/frameworks/#nanodjango). The documentation shows the setup of
each.

The [example project](https://github.com/mde-pach/django-async-db/tree/main/example) shows all of this in a small
application.

## Performance

With Django's default middleware and one processor core, a view that waits 50 ms for the database answers 1,777 requests
per second with asyncpg, and 1,012 with Django's own engine and its connection pool. Django's sync views are still faster
for short queries. The [benchmarks](https://mde-pach.github.io/django-async-db/benchmarks/) have the graphs, the method
and the cases where this package does not help.

## Limitations

- This is a new project, and it has not been used in production yet.
- `save()` methods, signal receivers and synchronous middleware run on the event loop when async code calls them. If
  they do slow work other than queries, they delay other requests.
- SQLite and Oracle have no async driver here. If one of your databases uses them, all async queries go through threads,
  as in standard Django.
- The package relies on internals of Django and SQLAlchemy. Only tested versions are allowed, so a new feature release
  of Django (6.2, for example) needs a new release of this package.

## License

MIT
