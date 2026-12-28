"""The databases for Django's own tests: see run.py."""

import os
from typing import Any

from tests.servers import address

ENGINE = os.environ["DATABASE"]


def database(name: str) -> dict[str, Any]:
    options: dict[str, Any] = {"driver": os.environ["DRIVER"]} if ENGINE == "postgresql" else {}
    return {
        **address(ENGINE),
        "ENGINE": f"django_async_db.{ENGINE}",
        "OPTIONS": options,
        "TEST": {"NAME": f"test_django_{os.getpid()}_{name}"},
    }


DATABASES = {"default": database("default"), "other": database("other")}
SECRET_KEY = "django_tests_secret_key"  # some tests compare signatures
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
USE_TZ = False
