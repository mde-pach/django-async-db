"""The same project for each setup: only the database changes, and whether the views are async."""

import os

engine, *options = os.environ["SETUP"].split(",")  # such as "django.db.backends.postgresql,pool"
CONNECTIONS = 300

SECRET_KEY = "only for the benchmark"
ALLOWED_HOSTS = ["*"]
ROOT_URLCONF = "shop.sync_views" if "sync" in options else "shop.async_views"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "shop",
    *(["django_async_db"] if engine.startswith("django_async_db") else []),
]
# those of `startproject`, or none
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
if "bare" in options:
    MIDDLEWARE = []
IS_MYSQL = engine.endswith("mysql")

pool = {"max_size": CONNECTIONS, "timeout": 30}
DATABASES = {
    "default": {
        "ENGINE": engine,
        "NAME": "bench",
        "USER": "root" if IS_MYSQL else "postgres",
        "HOST": "db",
        "OPTIONS": {
            # Django's default is to open a connection for each request; `pool` is its own option, for PostgreSQL only
            **({"pool": pool} if "pool" in options or engine.startswith("django_async_db") else {}),
            **({"driver": options[0]} if options and options[0] in ("asyncpg", "psycopg") else {}),
        },
    }
}
