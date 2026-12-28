"""Values that nobody thought of: what is written, read and found is the same as with Django's threads."""

import asyncio
import os
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from django.db import Error, connection, models, transaction
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from django_async_db import run_sync
from django_async_db.bridge import wait

ENGINE = os.environ["DATABASE"]
if ENGINE == "sqlite3":
    pytest.skip("Django's threads on both sides", allow_module_level=True)

pytestmark = pytest.mark.asyncio

EXAMPLES = int(os.environ.get("EXAMPLES", "50"))  # always the same ones
is_postgresql = ENGINE == "postgresql"


class Anything(models.Model):
    small = models.SmallIntegerField(null=True)
    whole = models.IntegerField(null=True)
    big = models.BigIntegerField(null=True)
    real = models.FloatField(null=True)
    price = models.DecimalField(max_digits=20, decimal_places=5, null=True)
    yes = models.BooleanField(null=True)
    short = models.CharField(max_length=20, null=True)
    text = models.TextField(null=True)
    data = models.BinaryField(null=True)
    day = models.DateField(null=True)
    hour = models.TimeField(null=True)
    at = models.DateTimeField(null=True)
    during = models.DurationField(null=True)
    key = models.UUIDField(null=True)
    json = models.JSONField(null=True)

    class Meta:
        app_label = "anything"


words = st.text(st.characters(codec="utf-8"))  # with "\x00", which PostgreSQL refuses
VALUES: dict[str, st.SearchStrategy[Any]] = {
    "small": st.integers(-(2**15) - 2, 2**15 + 2),
    "whole": st.integers(-(2**31) - 2, 2**31 + 2),
    "big": st.integers(-(2**63) - 2, 2**63 + 2),
    "real": st.floats(allow_nan=False, allow_infinity=is_postgresql),
    "price": st.decimals(Decimal(-(10**15)), Decimal(10**15), places=5),
    "yes": st.booleans(),
    "short": words,
    "text": words,
    "data": st.binary(),
    "day": st.dates(),
    "hour": st.times(),
    "at": st.datetimes(timezones=st.timezones() | st.just(None)),
    "during": st.timedeltas(),
    "key": st.uuids(),
    "json": st.recursive(
        st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False, allow_infinity=False) | words,
        lambda inner: st.lists(inner) | st.dictionaries(words, inner),
        max_leaves=8,
    ),
}


@pytest.fixture(autouse=True)
def table(databases: None) -> Iterator[None]:
    with connection.schema_editor() as editor:
        editor.create_model(Anything)
    connection.close()
    yield
    with connection.schema_editor() as editor:
        editor.delete_model(Anything)
    connection.close()


def tell(name: str, values: list[Any], is_async: bool) -> Any:
    """What the database has and finds, or the class of the error. Nothing stays."""
    found: list[Any] = []
    assert getattr(connection, "is_async", None) is is_async
    try:
        with transaction.atomic():
            for value in values:
                Anything.objects.create(**{name: value})
            Anything.objects.bulk_create([Anything(**{name: value}) for value in values])
            read = [*Anything.objects.order_by("pk").values_list(name, flat=True)]
            found = [bytes(one) if name == "data" and one is not None else one for one in read]
            if name != "json":
                found += [Anything.objects.filter(**{name: value}).count() for value in values]
                found += [Anything.objects.filter(**{f"{name}__in": values}).count()]
                found += [Anything.objects.filter(**{f"{name}__gte": value}).count() for value in values]
            transaction.set_rollback(True)
    except (Error, ValueError, OverflowError, ArithmeticError) as error:
        return type(error)
    finally:
        connection.close()
    return [repr(one) if isinstance(one, float) else one for one in found]


@pytest.mark.filterwarnings("ignore:DateTimeField")
@pytest.mark.parametrize("name", VALUES)
async def test_any_value(name: str) -> None:
    @settings(
        max_examples=EXAMPLES, derandomize=True, deadline=None, database=None, suppress_health_check=[*HealthCheck]
    )
    @given(st.lists(VALUES[name] | st.none(), min_size=1, max_size=4))
    def check(values: list[Any]) -> None:
        # not `to_thread`, which takes the connections of the task along
        with_threads = asyncio.get_running_loop().run_in_executor(None, tell, name, values, False)
        assert tell(name, values, True) == wait(with_threads)

    # it asks for connections one by one, so that the pool is used as well
    await run_sync(check)
