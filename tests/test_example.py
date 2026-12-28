"""The project of `example`, a plain Django one, with its server and a real database."""

import re
import subprocess
import sys
from collections.abc import Iterator
from contextlib import closing
from textwrap import dedent
from typing import Any

import httpx
import psycopg
import pymysql
import pytest

from .servers import ROOT, address, environment, ok, probe

EXAMPLE = ROOT / "example"


@pytest.fixture(params=["postgresql", "mysql"])
def database(request: pytest.FixtureRequest) -> Iterator[dict[str, str]]:
    """An empty one, with its tables, dropped at the end: the variables that the settings of the example read."""
    given = address(request.param)
    name = f"{given['TEST']['NAME']}_example"
    where: dict[str, Any] = {"host": given["HOST"], "port": int(given["PORT"]), "user": given["USER"]}
    admin: Any
    if request.param == "postgresql":
        admin = psycopg.connect(dbname=given["NAME"], autocommit=True, **where)
    else:
        admin = pymysql.connect(autocommit=True, **where)
    env = {"DB_NAME": name, "DB_USER": given["USER"], "DB_HOST": given["HOST"], "DB_PORT": given["PORT"]}
    env["DB_ENGINE"] = f"django_async_db.{request.param}"
    with closing(admin):
        admin.cursor().execute(f"create database {name}")
        try:
            ok("manage.py", "migrate", env=env, cwd=EXAMPLE)
            yield env
        finally:
            admin.cursor().execute(f"drop database {name}")


def test_the_views(database: dict[str, str]) -> None:
    command = [sys.executable, "-m", "uvicorn", "bookshop.asgi:application", "--port", "0"]
    with subprocess.Popen(
        command, cwd=EXAMPLE, env=environment(database), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True
    ) as server:
        assert server.stderr
        try:
            started = next(found for line in server.stderr if (found := re.search(r"running on (http://\S+)", line)))
            with httpx.Client(base_url=started[1], timeout=60) as client:
                dune = {"title": "Dune", "author": "Frank Herbert"}
                assert client.get("/books").json() == {"books": []}
                assert client.post("/books", data=dune).json() == {"books": [dune]}
                # the author of a book that is refused is not kept
                assert client.post("/books", data={"title": "Dune", "author": "Nobody"}).status_code == 409
                assert client.get("/counts").json() == {"authors": 1, "books": 1}
                assert client.get("/best").json() == client.get("/best-sync").json() == {"best": ["Frank Herbert: 1"]}
                assert client.get("/slow").json() == {"books": 1}
        finally:
            server.terminate()
            errors = server.stderr.read()
    [warning] = [line for line in errors.splitlines() if "blocked the event loop" in line]
    assert "bookshop.views._slow, called at " in warning and warning.count("views.py:") == 2


WHERE = dedent("""
    import asyncio, os, threading
    os.environ["DJANGO_SETTINGS_MODULE"] = "bookshop.settings"
    import django
    django.setup()

    from django.db.models.signals import post_save
    from django.test import AsyncClient
    from django.test.utils import setup_test_environment

    setup_test_environment()  # for the host of the client
    result = []
    post_save.connect(lambda **_: result.append(threading.current_thread() is threading.main_thread()), weak=False)
    book = {"title": "Dune", "author": "Frank Herbert"}
    answer = asyncio.run(AsyncClient().post("/books", book))
    assert answer.status_code == 200
""")


def test_the_orm_leaves_its_threads(database: dict[str, str]) -> None:
    """The same view, with the engine of Django and with ours: where the author and the book are saved."""
    assert probe(WHERE, env=database, cwd=EXAMPLE) == [True, True]
    ok("manage.py", "flush", "--no-input", env=database, cwd=EXAMPLE)
    engine = database["DB_ENGINE"].replace("django_async_db", "django.db.backends")
    code = f"import pymysql; pymysql.install_as_MySQLdb()\n{WHERE}" if "mysql" in engine else WHERE
    assert probe(code, env={**database, "DB_ENGINE": engine}, cwd=EXAMPLE) == [False, False]
