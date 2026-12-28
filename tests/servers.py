"""The databases of the tests, and commands run as a user does."""

import json
import os
import subprocess
import sys
from pathlib import Path
from textwrap import dedent
from typing import Any

import pytest

ROOT = Path(__file__).parent.parent
#: Seconds until something counts as stuck, not slow.
STUCK = 600
#: Where the services of the CI are. Elsewhere, POSTGRESQL and MYSQL say it, as `user@host:port`.
IN_CI = {"postgresql": "postgres@127.0.0.1:5432", "mysql": "root@127.0.0.1:3306"}


def server(engine: str) -> dict[str, str]:
    """The variable that tells the address of a server, or none for SQLite."""
    if engine == "sqlite3":
        return {}
    name = engine.upper()
    if name in os.environ:
        return {name: os.environ[name]}
    if "CI" in os.environ and sys.platform == "linux":
        return {name: IN_CI[engine]}
    pytest.skip(f"no {name} server given")


def address(engine: str) -> dict[str, Any]:
    """What DATABASES says of it. Each process has a test database of its own."""
    test = {"NAME": f"test_async_db_{os.getpid()}"}
    if engine == "sqlite3":
        return {"NAME": ":memory:", "TEST": {"NAME": f"/tmp/{test['NAME']}.sqlite3"}}
    user, _, place = server(engine)[engine.upper()].partition("@")
    host, _, port = place.partition(":")
    name = "postgres" if engine == "postgresql" else "mysql"
    return {"NAME": name, "USER": user, "PASSWORD": "", "HOST": host, "PORT": port, "TEST": test}


def environment(env: dict[str, str]) -> dict[str, str]:
    return {**os.environ, **env}


def ok(*command: str, env: dict[str, str], cwd: Path = ROOT) -> str:
    """What a command of Python prints. It must succeed."""
    command = (sys.executable, *command)
    done = subprocess.run(
        command, cwd=cwd, env=environment(env), capture_output=True, text=True, timeout=STUCK, check=False
    )
    assert not done.returncode, done.stdout + done.stderr
    return done.stdout


def probe(code: str, env: dict[str, str], cwd: Path = ROOT) -> Any:
    """What `code` leaves in `result`."""
    return json.loads(ok("-c", f"{dedent(code)}\nimport json; print(json.dumps(result))", env=env, cwd=cwd))
