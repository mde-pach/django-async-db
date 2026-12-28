"""The projects of docs/frameworks.md, made from the code that the page shows, with their server and a real database."""

import re
import subprocess
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pymysql
import pytest

from .servers import ROOT, address, environment, ok

PAGE = (ROOT / "docs/frameworks.md").read_text()
START = (ROOT / "docs/index.md").read_text()

#: What the page leaves to the project of the reader.
SETTINGS = """
SECRET_KEY = "only for this test"
ROOT_URLCONF = "shop.urls"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
INSTALLED_APPS = ["django_async_db", "django.contrib.contenttypes", "django.contrib.auth", "shop"]
DATABASES = {"default": <database>}
"""
#: Which queries had a thread: added to a project, whose `/threads` tells it.
SEEN = """
import threading
from django.db.backends.utils import CursorWrapper
from django.http import JsonResponse

seen, execute = [], CursorWrapper.execute

def told(self, *args):
    seen.append(threading.current_thread() is not threading.main_thread())
    return execute(self, *args)

CursorWrapper.execute = told

async def threads(request):
    return JsonResponse(seen, safe=False)
"""
DJANGO = """
from django.urls import path
urlpatterns += [path("threads", threads)]
"""
NANODJANGO = """
app.route("/threads")(threads)
"""


def shown(section: str) -> dict[str, str]:
    """The files that a section of the page shows, by name."""
    text = PAGE if not section else PAGE.split(f"\n## {section}\n")[1].split("\n## ")[0]
    return {name: code for name, code in re.findall(r'```py title="(.+?)"\n(.*?)```', text, re.DOTALL)}


@contextmanager
def new_database(engine: str) -> Iterator[dict[str, Any]]:
    given = address(engine)
    name = f"{given['TEST']['NAME']}_frameworks"
    where: dict[str, Any] = {"host": given["HOST"], "port": int(given["PORT"]), "user": given["USER"]}
    admin: Any
    if engine == "postgresql":
        admin = psycopg.connect(dbname=given["NAME"], autocommit=True, **where)
    else:
        admin = pymysql.connect(autocommit=True, **where)
    with closing(admin):
        admin.cursor().execute(f"create database {name}")
        try:
            yield {**given, "NAME": name, "TEST": {}}
        finally:
            admin.cursor().execute(f"drop database {name}")


@pytest.fixture(params=["postgresql", "mysql"])
def database(request: pytest.FixtureRequest) -> Iterator[dict[str, Any]]:
    with new_database(request.param) as found:
        yield {**found, "ENGINE": f"django_async_db.{request.param}"}


def project(folder: Path, section: str, database: dict[str, Any]) -> list[str]:
    """Written, with its tables. What to run to serve it."""
    if section == "nanodjango":
        [(name, code)] = shown(section).items()
        written = re.sub(r'"default": \{.*?\n        \}', lambda _: f'"default": {database!r}', code, flags=re.DOTALL)
        assert written != code
        (folder / name).write_text(written + SEEN + NANODJANGO)
        ok("-m", "nanodjango", "manage", name, "makemigrations", "shop", env={}, cwd=folder)
        return ["nanodjango", "serve", name, "127.0.0.1:0"]
    (folder / "shop").mkdir()
    (folder / "settings.py").write_text(SETTINGS.replace("<database>", repr(database)))
    models = {"shop/models.py": shown("")["shop/models.py"]}
    for name, code in {**models, **shown(section)}.items():
        (folder / name).write_text(code)
    ok("-m", "django", "migrate", "--run-syncdb", env=of_django(folder), cwd=folder)
    return ["uvicorn", "django.core.asgi:get_asgi_application", "--factory", "--port", "0"]


def of_django(folder: Path) -> dict[str, str]:
    return {"DJANGO_SETTINGS_MODULE": "settings", "PYTHONPATH": str(folder)}


@contextmanager
def client(folder: Path, command: list[str]) -> Iterator[httpx.Client]:
    env = {} if command[0] == "nanodjango" else of_django(folder)
    if env:
        with (folder / "shop/urls.py").open("a") as urls:
            urls.write(SEEN + DJANGO)
    with subprocess.Popen(
        [sys.executable, "-m", *command],
        cwd=folder,
        env=environment(env),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    ) as server:
        assert server.stderr
        try:
            lines = []
            for line in server.stderr:
                lines.append(line)
                if found := re.search(r"running on (http://\S+)", line):
                    break
            else:
                raise AssertionError("".join(lines))
            with httpx.Client(base_url=found[1], timeout=60) as asking:
                yield asking
        finally:
            server.terminate()
            server.stderr.read()


def add(asking: httpx.Client, section: str, title: str, author: str) -> httpx.Response:
    book = {"title": title, "author": author}
    if section == "nanodjango":
        return asking.post("/api/books", params=book)
    return asking.post("/api/books", json=book)


@pytest.mark.parametrize("section", ["Django Ninja", "Django REST framework", "nanodjango"])
def test_the_page(tmp_path: Path, section: str, database: dict[str, Any]) -> None:
    with client(tmp_path, project(tmp_path, section, database)) as asking:
        assert asking.get("/api/books").json() == []
        first = add(asking, section, "Dune", "Frank Herbert")
        assert first.is_success, first.text
        assert {**first.json(), "id": 1} == {"id": 1, "title": "Dune", "author": "Frank Herbert"}
        with ThreadPoolExecutor(8) as pool:
            answers = [*pool.map(lambda number: add(asking, section, f"Book {number}", "Frank Herbert"), range(40))]
        assert all(answer.is_success for answer in answers)
        books = asking.get("/api/books").json()
        assert len(books) == 41 and {book["author"] for book in books} == {"Frank Herbert"}
        threads = asking.get("/threads").json()
        assert threads and not any(threads)


def test_the_views_of_rest_framework_itself(tmp_path: Path, database: dict[str, Any]) -> None:
    """Sync ones, as the page says: they work, in a thread."""
    command = project(tmp_path, "Django REST framework", database)
    (tmp_path / "shop/urls.py").write_text("""
from django.urls import include, path
from rest_framework import routers, serializers, viewsets
from .models import Author

class AuthorSerializer(serializers.ModelSerializer):
    class Meta:
        model = Author
        fields = ["id", "name"]

class Authors(viewsets.ModelViewSet):
    queryset = Author.objects.order_by("id")
    serializer_class = AuthorSerializer

router = routers.DefaultRouter()
router.register("authors", Authors)
urlpatterns = [path("api/", include(router.urls))]
""")
    with client(tmp_path, command) as asking:
        made = asking.post("/api/authors/", json={"name": "Frank"})
        assert made.status_code == 201
        where = f"/api/authors/{made.json()['id']}/"
        assert asking.post("/api/authors/", json={"name": "Frank"}).status_code == 400  # unique
        assert asking.patch(where, json={"name": "Jane"}).json()["name"] == "Jane"
        assert [author["name"] for author in asking.get("/api/authors/").json()] == ["Jane"]
        assert asking.delete(where).status_code == 204
        threads = asking.get("/threads").json()
        assert threads and all(threads)
