# How it works

## Sync code that waits

Django's ORM is sync code, and its async methods are thin: `aget` calls `get` in a thread. Python cannot `await` in a sync
function, so `get` itself cannot use an async driver.

A greenlet can. It is a function that can be paused anywhere, even deep in sync code. Here `aget` runs `get` in a
greenlet, on the event loop. When `get` reaches the database, the greenlet is paused, and the event loop waits for the
async driver while it serves other requests. The answer then resumes `get` where it was. SQLAlchemy does this for its own
ORM: the greenlets, the pool and some adapters for the drivers are its own, which is why it is a dependency.

So the ORM is Django's: it compiles the queries, makes the objects, sends the signals and handles the transactions.

## What is replaced

In Django and asgiref, once the app is installed:

| What | Why |
| --- | --- |
| `sync_to_async`, for the ORM, content types and database sessions | the async methods use a greenlet instead of a thread |
| what `django.db.connections` keeps connections in | a query or a transaction has its own connection, instead of that of the thread |
| the check behind `SynchronousOnlyOperation` | sync queries are allowed in a greenlet; they are still refused in plain async code |
| `async_to_sync` | in a greenlet, it can wait for the event loop it is on |
| with PostgreSQL, the text of `IN` and the type of primary keys | asyncpg prepares one query for any values; other connections are not affected |

The docstrings of the modules in
[the source](https://github.com/mde-pach/django-async-db/tree/main/src/django_async_db) say what each one does in the
library, why it changes and what it costs.

## The warning

Between two pauses of the greenlet, the event loop is blocked. The time is taken before and after each of these steps,
and the time of the processor tells a calculation from a wait.

Measured on a laptop (Apple silicon, Python 3.14), this takes 2 to 3 microseconds of processor time for each step, and
there are a few steps in a query. When it is off, the only thing left is a comparison, which does not show in the
measures.

## Versions

Some of what is used in Django, asgiref, SQLAlchemy, asyncpg and psycopg is private, and may change in any version. So
the versions are limited to those that the tests run with:

| Library | Versions |
| --- | --- |
| Django | 5.2 to 6.1, every release |
| asgiref | 3.14 and later 3.x |
| SQLAlchemy | 2.1.7 and later 2.1.x |
| asyncpg | 0.32 |
| psycopg | 3.2 and later; 3.3 with asyncpg |

## Tests

- [Django's own tests](https://github.com/django/django/tree/main/tests) run on each async driver: all those of the apps
  that have models. The run is one sync function, bridged from its start to its end, as SQLAlchemy does for its async
  drivers. What cannot pass there is
  [listed with the reasons](https://github.com/mde-pach/django-async-db/blob/main/tests/django_suite/expected.py).
- Tasks are cancelled at each moment where they wait, one after the other: what they wrote is there in full or not at
  all, and no connection is lost.
- Connections are closed by the server in the middle of a transaction or of a reading, and pools are exhausted.
- Generated values are written, read and searched with the async driver, and compared with Django's sync one.

The tests run on Linux with PostgreSQL 17 and MySQL 8.4, with the oldest versions allowed, with each version of Django,
and on each version of Python from 3.11. On macOS, the tests that need no server run too. Windows is not tested.
