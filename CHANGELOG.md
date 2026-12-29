# Changelog

## [0.1.0] - 2026-12-28

First version.

- Django's async ORM on async drivers: PostgreSQL with asyncpg or psycopg 3, MySQL and MariaDB with aiomysql.
- `atomic` for async code, and `run_sync` for sync code that uses the ORM.
- Synchronous middleware runs without a thread, and keeps its `threading.local` data separate for each request.
- A warning when sync code blocks the event loop.
- Tested with Django's own tests on each async driver.
- `install`, `on_threads` and `close_pools` for a framework built on top.
