"""The tests of tests/engines, with each driver. Those of PostgreSQL and MySQL need their servers: see servers.py."""

import pytest

from .servers import ok, server


@pytest.mark.parametrize(
    ("engine", "driver"),
    [("postgresql", "asyncpg"), ("postgresql", "psycopg"), ("mysql", "aiomysql"), ("sqlite3", "none")],
)
def test_with_each_engine(engine: str, driver: str) -> None:
    ok("-m", "pytest", "-q", "tests/engines", env={"DATABASE": engine, "DRIVER": driver, **server(engine)})
