"""The versions of Django that people read are those that can be installed: tests/versions/run.py tests each of them."""

import re
import tomllib
from typing import Any

from packaging.requirements import Requirement

from .servers import ROOT

PROJECT: dict[str, Any] = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
TOLD = re.findall(r"Framework :: Django :: (\d+\.\d+)", "\n".join(PROJECT["classifiers"]))


def test_the_dependency_allows_those_of_the_classifiers() -> None:
    [django] = [found for one in PROJECT["dependencies"] if (found := Requirement(one)).name == "django"]
    major, minor = map(int, TOLD[-1].split("."))
    assert [version for version in TOLD if version in django.specifier] == TOLD
    assert f"{major}.{minor + 1}" not in django.specifier


def test_the_readme_has_them() -> None:
    readme, docs = [(ROOT / name).read_text() for name in ("README.md", "docs/index.md")]
    assert f"badge/django-{TOLD[0]}%20to%20{TOLD[-1]}-" in readme
    assert all(f"- Django {TOLD[0]} to {TOLD[-1]}\n" in text for text in (readme, docs))
