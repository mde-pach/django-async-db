# Changelog

## [0.1.0] - 2026-12-28

First version.

- Django's async ORM on async drivers: PostgreSQL with asyncpg or psycopg 3, MySQL and MariaDB with aiomysql.
- `atomic` for async code, and `run_sync` for sync code that uses the ORM.
- A warning when sync code blocks the event loop.
- `install`, `on_threads` and `close_pools` for a framework built on top.
