# django-async-db

Django's own async ORM, on real async drivers.

`await Book.objects.aget()` exists in Django, but it sends the query to a thread. With this package, the same call waits
on the event loop for an async driver, and no thread is used. Your models, migrations and queries stay as they are.

| Database | Install | Driver of async code |
| --- | --- | --- |
| PostgreSQL | `django-async-db[asyncpg]` | asyncpg |
| PostgreSQL | `django-async-db[psycopg]` | psycopg 3 |
| MySQL, MariaDB | `django-async-db[mysql]` | aiomysql |
| SQLite, Oracle, others | `django-async-db` | none: Django's threads, with the same code |

## Start

Install it with the driver of your database:

```console
pip install "django-async-db[asyncpg]"
```

Add the app, and change the `ENGINE` of the database:

```{.python notest title="settings.py"}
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

Write async views, with the async methods of Django:

```{.python notest title="views.py"}
from django.http import JsonResponse


async def books(request):
    found = Book.objects.select_related("author").order_by("title")
    return JsonResponse({"books": [f"{book.title}, {book.author.name}" async for book in found]})
```

Serve the project with an ASGI server:

```console
uvicorn shop.asgi:application
```

`manage.py runserver` works too, but it is not an ASGI server: Django then keeps its threads.

The [example](https://github.com/mde-pach/django-async-db/tree/main/example) is a complete project:

```console
git clone https://github.com/mde-pach/django-async-db && cd django-async-db/example
docker compose up -d --wait
uv run python manage.py migrate
uv run uvicorn bookshop.asgi:application
```

## What to know first

- Sync views do not change: they use Django's sync driver, in their thread.
- Sync code that runs on the event loop can block it, `save()` methods and signal receivers included: see
  [code that blocks](guide.md#code-that-blocks).
- If one of the databases has no async driver, all of them use threads.
- It relies on private parts of Django, asgiref, SQLAlchemy and psycopg: see
  [the versions](how-it-works.md#versions).
- It is new, and not used in production yet.
