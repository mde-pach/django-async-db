# Benchmarks

The same small Django project, with and without this package. In short:

- **Compared with Django's async views**, the server answers 1.4 to 2.2 times as many requests per second as with Django's
  connection pool, with the default middleware. With five concurrent queries per request, the gain is 1.1 to 1.4 times.
- **Queries of one request run at the same time**: five queries of 10 ms take 18 ms instead of 64 ms.
- **The server keeps 7 threads**, where Django had up to 492.
- **It is not always faster.** For short queries, Django's sync views answer more requests, and this package uses more
  memory. See [where it does not help](#where-it-does-not-help).

## What is compared

| Name | Database engine | Views and server |
| --- | --- | --- |
| django-async-db, asyncpg | this package, with asyncpg | async, uvicorn |
| django-async-db, psycopg | this package, with psycopg 3 | async, uvicorn |
| Django | Django's, a new connection for each request (the default) | async, uvicorn |
| Django, pool | Django's, with its `pool` option | async, uvicorn |
| Django, sync views | Django's, with its `pool` option | sync, gunicorn with 50 threads |

All have the seven middleware of `startproject`, unless the graph says otherwise.

## A slow query

Each request waits 50 ms for the database. This is where an async driver matters most: the server has nothing to do but
wait.

![Requests per second with a query of 50 ms](images/slow-light.svg#only-light)
![Requests per second with a query of 50 ms](images/slow-dark.svg#only-dark)

With 500 clients, Django uses hundreds of threads for this, and this package none for the queries:

![Threads of the server](images/threads-light.svg#only-light)
![Threads of the server](images/threads-dark.svg#only-dark)

## A short query

Each request reads one row by its primary key. The database answers in well under a millisecond, so this measures the
work of Python.

![Requests per second when reading one row](images/row-light.svg#only-light)
![Requests per second when reading one row](images/row-dark.svg#only-dark)

## Response time

Here the server is not saturated. It receives the same number of requests per second in each setup: 200 for the first two
views, and 100 for the last one.

![Response time](images/times-light.svg#only-light)
![Response time](images/times-dark.svg#only-dark)

A single query takes the same time with and without this package. A request is faster when it can run several queries at
the same time, with `asyncio.gather()`.

## All views

The most requests per second, among 10, 50, 100, 250 and 500 clients:

| | django-async-db, asyncpg | django-async-db, psycopg | Django, pool | Django | Django, sync views |
| --- | ---: | ---: | ---: | ---: | ---: |
| Read one row | 2,348 | 2,074 | 1,069 | 681 | 2,852 |
| List 100 rows | 881 | 856 | 613 | 488 | 1,004 |
| Write in a transaction | 1,530 | 1,321 | 906 | 559 | 2,015 |
| One query of 50 ms | 1,777 | 2,170 | 1,012 | 524 | 911 |
| Five queries of 10 ms | 839 | 1,064 | 761 | 398 | 829 |

## Without middleware

Django runs synchronous middleware in a thread, for each async request. Without any middleware, Django does less of this
work, and the difference is smaller:

![Without middleware](images/bare-light.svg#only-light)
![Without middleware](images/bare-dark.svg#only-dark)

## MySQL

This package uses aiomysql, and Django mysqlclient. Django has no connection pool for MySQL, so it opens a connection for
each request: a part of the difference comes from the pool.

![MySQL](images/mysql-light.svg#only-light)
![MySQL](images/mysql-dark.svg#only-dark)

With 250 clients or more and five queries in each request, some requests to Django failed or took more than 10 seconds.
No request failed in any other setup.

## Where it does not help

- **Short queries in sync views.** Django's sync views read one row 2,852 times per second, against 2,348 with this
  package. If your views are synchronous, your queries are short and your threads are enough, there is no reason to
  change.
- **One query at a time, on a server that is not busy.** The response time is the same.
- **Many concurrent queries without middleware.** With five queries per request, Django with a pool reaches 1,313 requests
  per second, and this package 1,152. Each request still takes 18 ms instead of 64 ms when the server is not saturated.
- **Memory.** The server used up to 161 MB with asyncpg and 125 MB with psycopg, against 120 MB for Django with a pool,
  99 MB without one and 92 MB with sync views.

## How it is measured

- Each part runs in its own container on one laptop (Apple silicon, 8 cores): one core and 2 GB of memory for the server,
  two cores for the database, two for the program that sends the requests. The server is one process.
- At most 300 connections to the database, for all setups that have a pool. The database keeps its data in memory.
- Requests per second come from `wrk`, for 2 seconds at each number of clients.
- For the response times, requests leave at a fixed rate, whether the previous ones were answered or not, for 4 seconds. A
  slow answer then counts in full.
- Everything runs twice, in a random order, and the graphs show the average. A setup is measured again if other programs
  of the laptop used more than 1.5 cores on average meanwhile.
- Python 3.14, Django 6.1.4, asyncpg 0.32.0, psycopg 3.3.1, aiomysql 0.3.2, SQLAlchemy 2.1.7, uvicorn 0.58.0 with uvloop,
  gunicorn 27.0.1, PostgreSQL 17 and MySQL 8.4. Measured on 29 December 2026.

These steps are short, and a laptop is not a server. Most points differ by less than 12% between the two runs, but some by
20% or more and one by half, so do not read much into small differences. A real project also does more work in Python for each request,
which makes all these gains smaller. Measure your own.

The code and the results are in
[`benchmarks/`](https://github.com/mde-pach/django-async-db/tree/main/benchmarks). To run it, with Docker:

```sh
uv run python benchmarks/run.py
uv run python benchmarks/graphs.py
```
