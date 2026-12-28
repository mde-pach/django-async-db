# django-async-db

[![CI](https://github.com/mde-pach/django-async-db/actions/workflows/ci.yml/badge.svg)](https://github.com/mde-pach/django-async-db/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%20to%203.15-blue)
![OS](https://img.shields.io/badge/os-linux%20%7C%20macos-blue)
![License](https://img.shields.io/github/license/mde-pach/django-async-db)

Django's own async ORM, on real async drivers.

`await Book.objects.aget()` exists in Django, but it sends the query to a thread. With this package, the same call waits
on the event loop for an async driver, and no thread is used. Your models, migrations and queries stay as they are.

| Database | Install | Driver of async code |
| --- | --- | --- |
| PostgreSQL | `django-async-db[asyncpg]` | asyncpg |
| PostgreSQL | `django-async-db[psycopg]` | psycopg 3 |
| MySQL, MariaDB | `django-async-db[mysql]` | aiomysql |
| SQLite, Oracle, others | `django-async-db` | none: Django's threads, with the same code |

It needs Python 3.11 or later, and Django 5.2, 6.0 or 6.1.

## Install

```console
pip install "django-async-db[asyncpg]"
```

Two settings:

```python notest
INSTALLED_APPS = [
    "django_async_db",
    # ...
]
DATABASES = {
    "default": {
        "ENGINE": "django_async_db.postgresql",  # or "django_async_db.mysql"
        "NAME": "shop",
        # the rest does not change
    }
}
```

## A view

```python notest
from django.http import JsonResponse
from django_async_db import atomic


async def add_book(request):
    async with atomic():
        author, _ = await Author.objects.aget_or_create(name=request.POST["author"])
        book = await Book.objects.acreate(title=request.POST["title"], author=author)
    return JsonResponse({"id": book.pk})
```

Django's `transaction.atomic` has no `async with`: it only works in sync code. This `atomic` is a subclass of it, which
gives the task a connection of its own until the end of the block. Savepoints, `durable` and `on_commit` are Django's.

| Where | Which one |
| --- | --- |
| Sync views and functions, `save()`, commands | `transaction.atomic`, as before |
| A sync function that `run_sync` calls | `transaction.atomic`, as before |
| `async with`, or on an `async def` | `django_async_db.atomic` |

Serve the project with an ASGI server, such as uvicorn. There is a complete project in
[example](https://github.com/mde-pach/django-async-db/tree/main/example).

## Sync code called from async code

Most projects do not need this section: sync views do not change, and async code has `aget`, `acreate`, `async for`...

An async server answers all its requests in one thread. Each `await` tells it to serve the others meanwhile. A function
made with `def` cannot do that: during its queries, all the requests would wait. So Django refuses this:

```python notest
def compute_total(order):  # yours, or that of a library
    return sum(line.price for line in order.lines.all())


async def show_total(request):
    order = await Order.objects.aget(id=1)
    total = compute_total(order)  # SynchronousOnlyOperation
```

The best is a function made with `async def`. When you cannot rewrite it, `run_sync` calls it as it is:

```python notest
from django_async_db import run_sync

total = await run_sync(compute_total, order)
```

It is paused at each query, and the other requests go on. Django's way is `sync_to_async`, which gives the function to
another thread. Keep that one for what waits for something else than the database, such as an HTTP call or a file, and
for long calculations: `run_sync` would stop the other requests meanwhile.

## What it does not do

- **Sync views do not change.** They use Django's sync driver, in their thread.
- **Sync code on the event loop can block it.** Your `save()` methods and signal receivers now run there, and only their
  queries let the other requests go on. In development, a warning tells which code blocked, for how long and at which
  line: see [the guide](https://mde-pach.github.io/django-async-db/guide/#code-that-blocks).
- **SQLite and Oracle keep threads.** If one of your databases has no async driver, all of them use threads.
- **It relies on private parts** of Django, asgiref, SQLAlchemy and psycopg. So it only installs with the versions it is
  tested with, and a new version of Django has to be allowed here first.
- **It is new**: it is not used in production yet.

[Documentation](https://mde-pach.github.io/django-async-db/)
