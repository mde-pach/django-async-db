# Connections and drivers

## The pool

Each process has a pool of connections for async code, one for each database. Sync views have Django's connections, one
per thread, or [its own pool](https://docs.djangoproject.com/en/stable/ref/databases/#connection-pool) when `OPTIONS` has
a `pool`: count both in the limit of the server.

| In `OPTIONS["pool"]` | Default | |
| --- | --- | --- |
| `max_size` | 20 | Connections at most. A query waits for one when they are all used |
| `timeout` | 30 | Seconds it waits before an `OperationalError` |
| `max_lifetime` | 3600 | Seconds before a connection is replaced |

`CONN_HEALTH_CHECKS=True` checks a connection each time it is used. Without it, the first query after a restart of the
database fails, and the next ones get a new connection.

## asyncpg or psycopg

With `django-async-db[asyncpg]`, async code uses asyncpg. Sync code always uses psycopg. Values and errors are the same:
types that asyncpg does not read as psycopg does go through psycopg. A UUID is an object of a subclass of `uuid.UUID`.

psycopg is used in async code too when:

- `OPTIONS` has something that asyncpg does not have, such as `service` or `keepalives`;
- `DISABLE_SERVER_SIDE_CURSORS=True` or `OPTIONS={"prepare_threshold": None}`, which are for poolers like PgBouncer in
  transaction mode: they may give each query another connection, without the statements that asyncpg has prepared.

`OPTIONS={"driver": "psycopg"}` or `"asyncpg"` chooses. With a pooler, `"asyncpg"` keeps nothing prepared, and a query
outside of a transaction takes two more trips to the server.

PostgreSQL prepares a query once for each text, and asyncpg keeps the last 100. So that `id__in=[...]` and
`prefetch_related` have one text for any values, their list is sent as one parameter: the server sees `id = ANY($1)`
instead of `id IN ($1, $2, $3)`, which means the same, without a limit on the number of values. `str(queryset.query)` and
`connection.queries` still show `IN`.

When a request is cancelled while asyncpg opens its connection, asyncpg may log
`Future exception was never retrieved ... unexpected connection_lost() call`. Nothing is lost: it is about the connection
that was given up.

When a table changes while the server runs, asyncpg prepares its queries again. One case fails, once for the whole
process: a query that is not the first of its transaction, with `cached statement plan is invalid`.

## MySQL and MariaDB

Async code uses aiomysql. Sync code uses mysqlclient if it is installed, and PyMySQL, which comes with aiomysql, if not.

## When threads are used

`on_threads()` tells whether the current code uses Django's threads. It does when:

- one of the databases has no async driver, or has `cursor_factory` in its `OPTIONS`;
- the async code was called by sync code that has no event loop, with `async_to_sync`. Django does this for all async
  views under a WSGI server, `runserver` included;
- sync code further up has opened a transaction, as `TestCase` does.
