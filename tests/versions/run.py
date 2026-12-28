"""
Run the tests of this folder with every version of Django that pyproject.toml allows, those of PyPI at this moment.

    uv run python -m tests.versions.run            # all
    uv run python -m tests.versions.run 5.2.3 6.1  # these, allowed or not
"""

import json
import subprocess
import sys
import tomllib
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from packaging.requirements import Requirement
from packaging.version import Version

from tests.servers import ROOT

#: Versions tested at the same time.
WORKERS = 3
#: Seconds for one, which takes a few: a version that does not work can also wait forever.
STUCK = 180


def allowed() -> list[Version]:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    [django] = [found for one in project["dependencies"] if (found := Requirement(one)).name == "django"]
    with urllib.request.urlopen("https://pypi.org/pypi/Django/json", timeout=30) as answer:
        releases: dict[str, list[dict[str, Any]]] = json.load(answer)["releases"]
    published = [Version(name) for name, files in releases.items() if any(not file["yanked"] for file in files)]
    return sorted(django.specifier.filter(published))


def tested(version: Version) -> str | None:
    """What went wrong, if something did. The environment of the project does not change: Django is put over it."""
    command = ["uv", "run", "--no-sync", "--with", f"django=={version}", "python", "-c"]
    # it says which Django it has: the tests of another one would prove nothing
    code = f"import django, pytest, sys; assert django.__version__ == '{version}', django.__version__; "
    code += "sys.exit(pytest.main(['-q', '-p', 'no:cacheprovider', '--tb=short', 'tests/versions']))"
    try:
        done = subprocess.run([*command, code], cwd=ROOT, capture_output=True, text=True, timeout=STUCK, check=False)
    except subprocess.TimeoutExpired as stuck:
        print(f"Django {version}: stuck", flush=True)
        return f"Not finished after {STUCK} seconds.\n{(stuck.stdout or b'').decode()}"
    lines = done.stdout.strip().splitlines()
    print(f"Django {version}: {lines[-1] if lines else 'did not start'}", flush=True)
    return done.stdout + done.stderr if done.returncode else None


def main() -> int:
    versions = [Version(name) for name in sys.argv[1:]] or allowed()
    with ThreadPoolExecutor(WORKERS) as pool:
        failed = {version: text for version, text in zip(versions, pool.map(tested, versions), strict=True) if text}
    for version, text in failed.items():
        print(f"\n===== Django {version} =====\n{text}")
    print(f"\n{len(versions) - len(failed)} of {len(versions)} versions of Django work.")
    if failed:
        print("These do not:", *failed)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
