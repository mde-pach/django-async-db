import pytest


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """The CI runs the code of the README and the docs as tests: ours needs a Django project, which `example` is."""
    items[:] = [item for item in items if item.path.suffix != ".md"]
