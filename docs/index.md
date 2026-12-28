# django-async-db

**Async database backends for Django.** django-async-db runs the Django ORM on native asyncio drivers: asyncpg or
psycopg 3 for PostgreSQL, and aiomysql for MySQL and MariaDB.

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
- Django 5.2 to 6.1: [every release](https://github.com/mde-pach/django-async-db/tree/main/tests/versions) in this range is tested, patch releases included
- PostgreSQL, MySQL or MariaDB
- An ASGI server, such as Uvicorn, Hypercorn or Daphne

## Get started

Install the package with the driver for your database:

```console
pip install "django-async-db[asyncpg]"   # PostgreSQL, with asyncpg
pip install "django-async-db[psycopg]"   # PostgreSQL, with psycopg 3
pip install "django-async-db[mysql]"     # MySQL and MariaDB, with aiomysql
```

Add the app and change the database engine in your settings:

```{.python notest title="settings.py"}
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

Write async views with Django's own ORM methods:

```{.python notest title="views.py"}
from django.http import JsonResponse


async def books(request):
    found = Book.objects.select_related("author").order_by("title")
    return JsonResponse({"books": [f"{book.title}, {book.author.name}" async for book in found]})
```

Run the project with an ASGI server:

```console
uvicorn shop.asgi:application
```

`manage.py runserver` also works, but it is not an ASGI server, so async queries still go through threads.

The [example](https://github.com/mde-pach/django-async-db/tree/main/example) is a complete project:

```console
git clone https://github.com/mde-pach/django-async-db && cd django-async-db/example
docker compose up -d --wait
uv run python manage.py migrate
uv run uvicorn bookshop.asgi:application
```

Next: [transactions, concurrent queries and synchronous code](guide.md).

## Limitations

- This is a new project, and it has not been used in production yet.
- `save()` methods and signal receivers run on the event loop when they are called from async code. If they do slow work
  other than queries, they delay other requests: see [code that blocks](guide.md#code-that-blocks).
- SQLite and Oracle have no async driver here. If one of your databases uses them, all async queries go through threads,
  as in standard Django.
- The package relies on internals of Django and SQLAlchemy. Only tested versions are allowed, so a new feature release
  of Django (6.2, for example) needs a new release of this package: see [the versions](how-it-works.md#versions).
