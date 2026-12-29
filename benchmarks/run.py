"""
Compare Django with and without django-async-db, in containers: `uv run python benchmarks/run.py`.
It takes about 25 minutes, and more if other programs use the machine: it waits for them.

The server has one core, the database two and the load tool two. The setups run twice, in another order each time.
Everything goes to benchmarks/results.json, which benchmarks/graphs.py draws.
"""

import json
import platform
import random
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
IMAGE = NET = "django-async-db-bench"
SERVER, LOAD = f"{NET}-server", f"{NET}-load"
DATABASES = {"postgresql": f"{NET}-postgresql", "mysql": f"{NET}-mysql"}

ASGI = "uvicorn django.core.asgi:get_asgi_application --factory --host 0.0.0.0 --no-access-log --log-level error"
WSGI = "gunicorn django.core.wsgi:get_wsgi_application() --bind 0.0.0.0:8000 --threads 50 --keep-alive 60"
SETUPS = {
    "Django": ("django.db.backends.postgresql", ASGI),
    "Django, pool": ("django.db.backends.postgresql,pool", ASGI),
    "Django, sync views": ("django.db.backends.postgresql,pool,sync", WSGI),
    "django-async-db, asyncpg": ("django_async_db.postgresql,asyncpg", ASGI),
    "django-async-db, psycopg": ("django_async_db.postgresql,psycopg", ASGI),
    "Django, pool, no middleware": ("django.db.backends.postgresql,pool,bare", ASGI),
    "django-async-db, asyncpg, no middleware": ("django_async_db.postgresql,asyncpg,bare", ASGI),
    "Django, MySQL": ("django.db.backends.mysql", ASGI),
    "django-async-db, MySQL": ("django_async_db.mysql", ASGI),
}
VIEWS = ("row", "rows", "write", "slow", "several")
CLIENTS = (10, 50, 100, 250, 500)
#: Requests per second at which the time of the answers is taken.
RATES = {"row": 200, "slow": 200, "several": 100}

#: Cores that other programs may use while a setup is measured.
MOST_FOR_OTHERS = 1.5


def docker(*command: str, check: bool = True) -> str:
    done = subprocess.run(["docker", *command], capture_output=True, text=True, check=False)
    assert not check or not done.returncode, done.stderr + done.stdout
    return done.stdout


def works(*command: str) -> bool:
    """Whether a command that is tried until something is ready succeeds."""
    return not subprocess.run(["docker", *command], capture_output=True, check=False).returncode


def clean() -> None:
    docker("rm", "-f", "-v", SERVER, LOAD, *DATABASES.values(), check=False)
    docker("network", "rm", NET, check=False)


def build() -> None:
    for old in HERE.glob("*.whl"):
        old.unlink()
    subprocess.run(["uv", "build", "-q", "--wheel", "-o", HERE], cwd=HERE.parent, check=True)
    (HERE / ".gitignore").write_text("*.whl\n")  # `uv build` writes its own
    old = docker("images", "-q", IMAGE).strip()
    if docker("build", "-q", "-t", IMAGE, str(HERE)).strip().removeprefix("sha256:")[:12] != old and old:
        docker("rmi", old, check=False)


def start_databases() -> None:
    docker("network", "create", NET)
    limits = ("--network", NET, "--cpuset-cpus", "4,5", "--memory", "1g")
    docker(
        "run",
        "-d",
        "--name",
        DATABASES["postgresql"],
        *limits,
        "-e",
        "POSTGRES_HOST_AUTH_METHOD=trust",
        "-e",
        "POSTGRES_DB=bench",
        "--tmpfs",
        "/var/lib/postgresql/data",
        "--shm-size",
        "256m",
        "postgres:17",
        "-c",
        "max_connections=600",
        "-c",
        "synchronous_commit=off",
    )
    docker(
        "run",
        "-d",
        "--name",
        DATABASES["mysql"],
        *limits,
        "-e",
        "MYSQL_ALLOW_EMPTY_PASSWORD=yes",
        "-e",
        "MYSQL_DATABASE=bench",
        "--tmpfs",
        "/var/lib/mysql",
        "mysql:8.4",
        "--max-connections=600",
        "--innodb-flush-log-at-trx-commit=0",
    )
    docker(
        "run",
        "-d",
        "--name",
        LOAD,
        "--network",
        NET,
        "--cpuset-cpus",
        "6,7",
        "--memory",
        "512m",
        IMAGE,
        "sleep",
        "infinity",
    )
    ready = {"postgresql": "pg_isready -h 127.0.0.1", "mysql": "mysqladmin ping -h 127.0.0.1"}
    for name, command in ready.items():
        while not works("exec", DATABASES[name], *command.split()):
            time.sleep(0.5)


def only(database: str) -> None:
    """The other one waits: both have the same cores and the same name."""
    for name, container in DATABASES.items():
        docker("network", "disconnect", NET, container, check=False)
        docker("unpause" if name == database else "pause", container, check=False)
    docker("network", "connect", "--alias", "db", NET, DATABASES[database])


def start_server(setup: str) -> None:
    settings, command = SETUPS[setup]
    env = ("-e", f"SETUP={settings}", "-e", "DJANGO_SETTINGS_MODULE=settings", "-e", "PYTHONPATH=/project")
    docker("rm", "-f", SERVER, check=False)
    docker(
        "run",
        "-d",
        "--name",
        SERVER,
        "--network",
        NET,
        "--network-alias",
        "server",
        "--cpuset-cpus",
        "0",
        "--memory",
        "2g",
        *env,
        IMAGE,
        *command.split(),
    )
    code = "import urllib.request; urllib.request.urlopen('http://server:8000/row', timeout=5)"
    for _ in range(60):
        if works("exec", LOAD, "python", "-c", code):
            return
        time.sleep(0.25)
    raise AssertionError(docker("logs", SERVER) or setup)


class Watched(threading.Thread):
    """The most memory and threads that the server has, and connections that the database has, meanwhile."""

    def __init__(self, database: str) -> None:
        super().__init__(daemon=True)
        self.database, self.most, self.is_over = database, {"memory": 0.0, "threads": 0, "connections": 0}, False

    def run(self) -> None:
        count = (
            ["psql", "-U", "postgres", "-Atc", "select count(*) from pg_stat_activity where datname = 'bench'"]
            if self.database == "postgresql"
            else ["mysql", "-Ne", "select count(*) from information_schema.processlist where db = 'bench'"]
        )
        inside = "cat /sys/fs/cgroup/memory.current; grep ^inactive_file /sys/fs/cgroup/memory.stat; cat /sys/fs/cgroup/pids.current"
        while not self.is_over:
            memory, cache, threads = docker("exec", SERVER, "sh", "-c", inside).split("\n")[:3]
            found = {"memory": (int(memory) - int(cache.split()[1])) / 2**20, "threads": int(threads)}
            found["connections"] = int(docker("exec", DATABASES[self.database], *count).strip() or 0)
            self.most = {name: max(value, found[name]) for name, value in self.most.items()}
            time.sleep(0.2)

    def stop(self) -> dict[str, float]:
        self.is_over = True
        self.join()
        return self.most


def others() -> float:
    """How many cores the other programs of this machine use."""
    used = subprocess.run(["ps", "-A", "-o", "%cpu=,comm="], capture_output=True, text=True, check=True).stdout
    ours = ("OrbStack", "docker", "Docker", "ps", "com.apple.Virtualization")
    return (
        sum(
            float(line.split()[0])
            for line in used.splitlines()
            if not any(name in line.split(None, 1)[1] for name in ours)
        )
        / 100
    )


def wait_for_quiet() -> None:
    """The containers have five cores to themselves only if the rest of the machine does little."""
    quiet = 0
    while quiet < 5:
        quiet = quiet + 1 if others() < MOST_FOR_OTHERS else 0
        time.sleep(1)


def ramp(view: str, clients: int, seconds: float) -> dict[str, float]:
    said = docker(
        "exec",
        LOAD,
        "wrk",
        "-t",
        str(min(2, clients)),
        "-c",
        str(clients),
        "-d",
        f"{seconds}s",
        "--timeout",
        "10s",
        f"http://server:8000/{view}",
    )
    errors = sum(map(int, re.findall(r"(?:connect|read|write|timeout) (\d+)", said)))
    errors += sum(map(int, re.findall(r"Non-2xx or 3xx responses: (\d+)", said)))
    return {"rate": float(re.findall(r"Requests/sec:\s+([\d.]+)", said)[0]), "errors": errors}


def measured(setup: str, seconds: int) -> dict[str, Any]:
    """Measure when nothing else runs, and again if something did meanwhile."""
    while True:
        wait_for_quiet()
        used, is_over = [], threading.Event()

        def watch(used: list[float] = used, is_over: threading.Event = is_over) -> None:
            while not is_over.wait(1):
                used.append(others())

        watching = threading.Thread(target=watch, daemon=True)
        watching.start()
        found = measure(setup, seconds)
        is_over.set()
        watching.join()
        average = sum(used) / len(used)
        if average < MOST_FOR_OTHERS:
            return {**found, "others": average}
        print(f"again, the machine was busy ({average:.1f} cores): {setup}", flush=True)


def measure(setup: str, seconds: int) -> dict[str, Any]:
    database = "mysql" if "MySQL" in setup else "postgresql"
    only(database)
    start_server(setup)
    found: dict[str, Any] = {"ramp": {}, "times": {}}
    for view in VIEWS:
        ramp(view, 10, 1)  # warm
        watched = Watched(database)
        watched.start()
        found["ramp"][view] = {clients: ramp(view, clients, seconds) for clients in CLIENTS}
        found["ramp"][view]["most"] = watched.stop()
    start_server(setup)
    for view, rate in RATES.items():
        ramp(view, 10, 1)
        said = docker("exec", LOAD, "python", "load.py", f"/{view}", str(rate), str(2 * seconds))
        found["times"][view] = json.loads(said)
    return found


def main() -> None:
    seconds, rounds = (1, 1) if "--trial" in sys.argv else (2, 2)
    clean()
    build()
    begun, runs = time.time(), []
    try:
        start_databases()
        for name in DATABASES:
            only(name)
            docker(
                "run", "--rm", "--network", NET, "-e", f"SETUP=django.db.backends.{name}", IMAGE, "python", "fill.py"
            )
        for number in range(rounds):
            for setup in random.sample([*SETUPS], len(SETUPS)):
                runs.append({"round": number, "setup": setup, **measured(setup, seconds)})
                print(f"{(time.time() - begun) / 60:.1f} min: {setup}", flush=True)
        versions = docker("run", "--rm", IMAGE, "pip", "freeze").split()
    finally:
        clean()
        for wheel in HERE.glob("*.whl"):
            wheel.unlink()
    about: dict[str, Any] = {"date": time.strftime("%Y-%m-%d"), "machine": f"{platform.machine()} {platform.system()}"}
    about |= {"seconds": seconds, "rounds": rounds, "versions": [one for one in versions if "==" in one]}
    target = HERE / ("trial.json" if "--trial" in sys.argv else "results.json")
    target.write_text(json.dumps({"about": about, "runs": runs}, indent=1))


if __name__ == "__main__":
    main()
