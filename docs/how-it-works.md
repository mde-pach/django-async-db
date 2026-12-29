# Why and how it is built

## The problem

Django has supported async views since version 3.1, and its ORM has had async methods since 4.1. But under these methods,
everything is still synchronous. `aget()` calls `get()` in a worker thread, and that thread waits for the database:

```text
Django
  await Book.objects.aget()  ->  worker thread  ->  get()  ->  synchronous driver  ->  database
                                 (blocked until the database answers)

django-async-db
  await Book.objects.aget()  ->  get()  ->  async driver  ->  database
                                 (paused: the event loop serves other requests)
```

This has two consequences for an async project:

- The queries of a request run one after the other, even with `asyncio.gather()`: they share one thread.
- There are no async transactions, because a transaction belongs to the connection of a thread.

Async drivers such as asyncpg solve this for other ORMs. Django cannot use them, because its database backends are
written with synchronous code.

This project started inside [unchained](https://github.com/Paperz-org/unchained), an async-first framework built on
Django, which needed the ORM to be async too. Nothing in it was specific to that framework, so it became a package that
any Django project can use.

## The options

**Rewrite the ORM with `async def`.** This is the direct solution, but Django's ORM is large: the query compiler, the
model methods, relations, signals and transactions would all exist twice, and follow each release of Django. Code that
extends the ORM, in projects and in libraries, would need an async version as well.

**Use another ORM.** SQLAlchemy and others support async drivers. A Django project would lose its models, its migrations,
the admin, and every library that uses them.

**Keep Django's ORM and change how it waits.** Only one thing in the ORM really needs to be async: the moment when it
waits for the database. If synchronous code could be paused there, the rest could stay as it is.

This package does the last one. SQLAlchemy chose the same solution for its own ORM, and has used it since version 1.4.

## How synchronous code can wait

Python cannot `await` inside a function defined with `def`. A [greenlet](https://greenlet.readthedocs.io/) can do
something equivalent: it runs a function that can be paused at any point, even many calls deep, and resumed later.

When you call `await Book.objects.aget(id=1)`:

1. Django's own `get()` starts in a greenlet, on the event loop.
2. It builds the query and calls the database driver, as always.
3. The driver is an adapter. It pauses the greenlet and gives the event loop the coroutine of asyncpg, psycopg or
   aiomysql.
4. The event loop serves other requests until the database answers.
5. The greenlet resumes with the answer, and `get()` creates the object.

So the ORM is Django's: it compiles the queries, creates the objects, sends the signals and handles the transactions.
The greenlet functions, the connection pool and part of the driver adapters are SQLAlchemy's, which is why it is a
dependency. They have been used in production for years, and writing them again would only add bugs.

## Connections and transactions

Django keeps one connection per thread. On an event loop, all requests share one thread, so this package keeps
connections in another way:

- Outside of a transaction, each query takes a connection from the pool and gives it back. Several queries of one request
  can run at the same time.
- `async with atomic()` gives one connection to the current task until the end of the block. Then it runs the code of
  Django's `transaction.atomic`.

## Middleware

An async request uses no thread only if nothing in it needs one. In Django, one synchronous middleware is enough to give
every request a thread, and `startproject` enables seven of them. So this package runs the synchronous middleware in a
greenlet too, all of it in one.

Code that had a thread for each request may count on it. The most common case is a middleware that keeps the current user
in a `threading.local`: on an event loop, a request could see the user of another one. So each request gets its own
content for all `threading.local` objects, which is put in place each time its code runs. This does not depend on a list
of libraries: every object is found when the project starts, or when it is created later.

## What it costs

- **Greenlets and the pool add work to each query.** It is less than the trips to a thread that they replace, but more than
  plain synchronous code: for short queries, Django's sync views still answer more requests per second.
- **It uses more memory** than Django's own engines, mostly with asyncpg.
- **Synchronous code runs on the event loop**, including your `save()` methods, signal receivers and synchronous
  middleware. Queries let the loop go, but anything else that is slow blocks it. A
  [warning](guide.md#code-that-blocks) finds such code in development.
- **It depends on private parts of Django**, listed below. Each release of Django is tested before it is allowed.

The [benchmarks](benchmarks.md) show what this gives in practice.

## What is replaced in Django

Once the app is installed:

| What | Why |
| --- | --- |
| `sync_to_async`, for the ORM, content types, database sessions and the async paginator | the async methods use a greenlet instead of a thread |
| what `django.db.connections` keeps connections in | a query or a transaction has its own connection, instead of that of the thread |
| the check behind `SynchronousOnlyOperation` | synchronous queries are allowed in a greenlet; they are still refused in plain async code |
| how the middleware is loaded, for ASGI | synchronous middleware runs in a greenlet instead of a thread |
| the receivers of signals called with `asend()`, and the end of a request | they run on the event loop; the connections of a thread are only closed if there is one |
| `threading.local` | each request has its own content |
| `async_to_sync` | in a greenlet, it can wait for the event loop it is on |
| with PostgreSQL, the text of `IN` and the type of primary keys | asyncpg prepares one query for any values; other connections are not affected |

The docstrings of the modules in
[the source](https://github.com/mde-pach/django-async-db/tree/main/src/django_async_db) say what each one does in the
library, why it changes and what it costs.

## The warning about blocking code

Between two pauses of the greenlet, the event loop is blocked. The package takes the time before and after each of these
steps, and the processor time tells a calculation from a wait.

Measured on a laptop (Apple silicon, Python 3.14), this takes 2 to 3 microseconds of processor time for each step, and
there are a few steps in a query. When it is off, the only thing left is a comparison, too small to measure.

## Versions

Some of what is used in Django, asgiref, SQLAlchemy, asyncpg and psycopg is private, and may change in any version. So
the versions are limited to those that the tests run with:

| Library | Versions |
| --- | --- |
| Django | 5.2 to 6.1 |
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
