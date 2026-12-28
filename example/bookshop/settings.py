import os

SECRET_KEY = "only for this example"
DEBUG = True
ROOT_URLCONF = "bookshop.urls"
MIDDLEWARE = ["django.middleware.security.SecurityMiddleware", "django.middleware.common.CommonMiddleware"]
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True

# the two settings of django-async-db: this app, and the engine of the database
INSTALLED_APPS = ["django_async_db", "bookshop"]
DATABASES = {
    "default": {
        "ENGINE": os.environ.get("DB_ENGINE", "django_async_db.postgresql"),
        "NAME": os.environ.get("DB_NAME", "postgres"),
        "USER": os.environ.get("DB_USER", "postgres"),
        "HOST": os.environ.get("DB_HOST", "127.0.0.1"),
        "PORT": os.environ.get("DB_PORT", "5432"),
    }
}
