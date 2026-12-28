"""
Django's ORM on async drivers, without threads.

`await Book.objects.aget()` runs Django's own sync code in a greenlet, as SQLAlchemy does: when it reaches
the database, the greenlet steps aside and the event loop waits for the async driver. The greenlets, the
drivers and the pool are SQLAlchemy's; which connection a task uses, and Django's transactions, are here.

    INSTALLED_APPS = [..., "django_async_db"]
    DATABASES = {"default": {"ENGINE": "django_async_db.postgresql", ...}}

Databases with another engine keep Django's threads, with the same interface.
"""

from .pools import close_pools
from .scopes import install, on_threads, run_sync
from .transaction import atomic

__all__ = ["atomic", "close_pools", "install", "on_threads", "run_sync"]
