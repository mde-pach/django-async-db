# Reference

## Settings

| Setting | Default | |
| --- | --- | --- |
| `INSTALLED_APPS` | | needs `"django_async_db"` |
| `DATABASES[...]["ENGINE"]` | | `"django_async_db.postgresql"` or `"django_async_db.mysql"` |
| `DATABASES[...]["OPTIONS"]["pool"]` | | the size of [the pool](connections.md#the-pool) |
| `DATABASES[...]["OPTIONS"]["driver"]` | see [asyncpg or psycopg](connections.md#asyncpg-or-psycopg) | `"asyncpg"` or `"psycopg"`, for PostgreSQL |
| `ASYNC_DB_BLOCKING_LIMIT` | `0.1` with `DEBUG`, `None` without | seconds that sync code may [block the event loop](guide.md#code-that-blocks) before a warning; `None` turns it off |
| `ASYNC_DB_MIDDLEWARE_IN_THREADS` | `[]` | paths of synchronous [middleware](guide.md#middleware) to keep in a thread |

## For a project

All of it is imported from `django_async_db`.

`atomic(using=None, savepoint=True, durable=False)`
:   Django's `transaction.atomic`, for `with`, `async with`, sync and async functions.

`await run_sync(function, *args, **kwargs)`
:   Calls sync code that uses the ORM, on the event loop. It returns what the function returns.

## For a framework on top of Django

`install()`
:   What the app in `INSTALLED_APPS` does, for a framework that starts Django in its own way. Call it after
    `django.setup()`; a second call does nothing. It does not change `DATABASES`: the `ENGINE` still has to be one of
    this package.

`on_threads()`
:   Whether queries now use Django's threads instead of an async driver: see
    [when threads are used](connections.md#when-threads-are-used). To be called from async code.

`await close_pools()`
:   Closes the async connections of the running event loop. The end of `asyncio.run`, or of the server, does it already:
    this is to do it before.
