"""One Django project with a database for each async driver, so that a version of Django is tested in seconds."""

import os
import threading
from collections.abc import Iterator
from typing import Any

import django
import pytest
from django.conf import settings

from tests.servers import address

DRIVERS = {"asyncpg": "postgresql", "psycopg": "postgresql", "aiomysql": "mysql"}


def _database(driver: str) -> dict[str, Any]:
    engine = DRIVERS[driver]
    given = address(engine)
    name = f"{given['TEST']['NAME']}_{driver}"
    options = {"driver": driver} if engine == "postgresql" else {}
    return {**given, "ENGINE": f"django_async_db.{engine}", "OPTIONS": options, "TEST": {"NAME": name}}


def pytest_configure() -> None:
    settings.configure(
        DATABASES={"default": _database("asyncpg"), **{driver: _database(driver) for driver in DRIVERS}},
        INSTALLED_APPS=[
            "django_async_db",
            "django.contrib.contenttypes",
            "django.contrib.sessions",
            "tests.versions",
        ],
        USE_TZ=True,
        ROOT_URLCONF="tests.versions.views",
        ALLOWED_HOSTS=["*"],
        SECRET_KEY=os.urandom(16).hex(),
        DEFAULT_AUTO_FIELD="django.db.models.BigAutoField",
    )
    django.setup()


@pytest.fixture(scope="session", autouse=True)
def databases() -> Iterator[None]:
    from django.db import connections

    names = {driver: connections[driver].settings_dict["NAME"] for driver in DRIVERS}
    for driver in DRIVERS:
        connections[driver].creation.create_test_db(verbosity=0, autoclobber=True, serialize=False)
    # what names no database, such as the sessions, uses the first
    connections["default"].settings_dict["NAME"] = connections["asyncpg"].settings_dict["NAME"]
    yield
    connections.close_all()
    for driver, name in names.items():
        connections[driver].creation.destroy_test_db(name, verbosity=0)


@pytest.fixture
def made(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The threads that start meanwhile."""
    names: list[str] = []
    start = threading.Thread.start

    def told(self: threading.Thread) -> None:
        names.append(self.name)
        start(self)

    monkeypatch.setattr(threading.Thread, "start", told)
    return names
