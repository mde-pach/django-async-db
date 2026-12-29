"""Draw benchmarks/results.json into docs/images, for light and dark pages, and print the tables of docs/benchmarks.md."""

import json
import sys
from pathlib import Path
from statistics import mean
from typing import Any

HERE = Path(__file__).parent
IMAGES = HERE.parent / "docs/images"
THEMES = {
    "light": {"surface": "#ffffff", "text": "#191919", "quiet": "#666666", "grid": "#e6e6e6"},
    "dark": {"surface": "#191919", "text": "#efefef", "quiet": "#9c9c9c", "grid": "#383838"},
}
#: Each setup keeps its color in every graph.
COLORS = {
    "django-async-db, asyncpg": ("#257de0", "#338ced"),
    "Django, pool": ("#f47230", "#e76624"),
    "django-async-db, psycopg": ("#00b894", "#00a888"),
    "Django": ("#f2a600", "#d28e05"),
    "Django, sync views": ("#ee7fac", "#e24d8b"),
    "django-async-db, asyncpg, no middleware": ("#257de0", "#338ced"),
    "Django, pool, no middleware": ("#f47230", "#e76624"),
    "django-async-db, MySQL": ("#257de0", "#338ced"),
    "Django, MySQL": ("#f2a600", "#d28e05"),
}
POSTGRESQL = [name for name in COLORS if "MySQL" not in name and "no middleware" not in name]
BARE = [name for name in COLORS if "no middleware" in name]
MYSQL = [name for name in COLORS if "MySQL" in name]
FONT = "font-family='system-ui, -apple-system, Segoe UI, Helvetica, Arial, sans-serif'"


def load() -> dict[str, Any]:
    """For each setup, the average of its rounds."""
    runs = json.loads((HERE / ("trial.json" if "--trial" in sys.argv else "results.json")).read_text())["runs"]
    found: dict[str, Any] = {}
    for setup in COLORS:
        mine = [run for run in runs if run["setup"] == setup]
        views = mine[0]["ramp"]
        found[setup] = {
            "ramp": {
                view: {
                    int(clients): mean(run["ramp"][view][clients]["rate"] for run in mine)
                    for clients in views[view]
                    if clients != "most"
                }
                for view in views
            },
            "most": {
                view: {name: mean(run["ramp"][view]["most"][name] for run in mine) for name in views[view]["most"]}
                for view in views
            },
            "times": {
                view: {part: mean(run["times"][view][part] or 0 for run in mine) for part in ("p50", "p95", "failed")}
                for view in mine[0]["times"]
            },
        }
    return found


def steps(most: float) -> list[float]:
    """Round numbers for an axis, up to `most` or a little more."""
    size = next(unit * 10**power for power in range(6) for unit in (1, 2, 5) if most / (unit * 10**power) <= 5)
    return [size * number for number in range(int(-(-most // size)) + 1)]


def written(value: float) -> str:
    return f"{value:,.0f}" if value >= 10 or value == int(value) else f"{value:.1f}"


def text(x: float, y: float, said: str, color: str, size: int = 12, anchor: str = "start", weight: int = 400) -> str:
    said = said.replace("&", "&amp;").replace("<", "&lt;")
    return f"<text x='{x:.1f}' y='{y:.1f}' fill='{color}' font-size='{size}' text-anchor='{anchor}' font-weight='{weight}'>{said}</text>"


def page(width: int, height: int, title: str, subtitle: str, body: list[str], theme: dict[str, str]) -> str:
    head = [text(24, 32, title, theme["text"], 17, weight=600), text(24, 52, subtitle, theme["quiet"], 13)]
    return "\n".join(
        [
            f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {width} {height}' width='{width}' height='{height}' {FONT} role='img'>",
            f"<title>{title}</title>",
            f"<rect width='{width}' height='{height}' rx='8' fill='{theme['surface']}'/>",
            *head,
            *body,
            "</svg>\n",
        ]
    )


def legend(names: list[str], mode: int, theme: dict[str, str], y: float) -> list[str]:
    found, x = [], 24.0
    for name in names:
        found.append(f"<rect x='{x}' y='{y - 9}' width='10' height='10' rx='3' fill='{COLORS[name][mode]}'/>")
        found.append(text(x + 16, y, name, theme["quiet"]))
        x += 34 + 6.6 * len(name)
    return found


def lines(found: dict[str, Any], view: str, names: list[str], title: str, subtitle: str, mode: int) -> str:
    """Requests per second for each number of clients."""
    theme = [*THEMES.values()][mode]
    width, height, left, right, top, bottom = 760, 380, 64, 24, 100, 48
    clients = [*found[names[0]]["ramp"][view]]
    ticks = steps(max(max(found[name]["ramp"][view].values()) for name in names))

    def at(position: int, value: float) -> tuple[float, float]:
        return (
            left + position * (width - left - right) / (len(clients) - 1),
            height - bottom - value / ticks[-1] * (height - top - bottom),
        )

    body = legend(names, mode, theme, 78)
    for tick in ticks:
        y = at(0, tick)[1]
        body.append(f"<line x1='{left}' x2='{width - right}' y1='{y:.1f}' y2='{y:.1f}' stroke='{theme['grid']}'/>")
        body.append(text(left - 8, y + 4, f"{tick:,.0f}", theme["quiet"], anchor="end"))
    for position, count in enumerate(clients):
        body.append(text(at(position, 0)[0], height - bottom + 20, str(count), theme["quiet"], anchor="middle"))
    body.append(
        text((left + width - right) / 2, height - 8, "clients at the same time", theme["quiet"], anchor="middle")
    )
    for name in reversed(names):
        points = [at(position, found[name]["ramp"][view][count]) for position, count in enumerate(clients)]
        path = " ".join(f"{x:.1f},{y:.1f}" for x, y in points)
        color = COLORS[name][mode]
        body.append(
            f"<polyline points='{path}' fill='none' stroke='{color}' stroke-width='2' stroke-linejoin='round' stroke-linecap='round'/>"
        )
        body += [
            f"<circle cx='{x:.1f}' cy='{y:.1f}' r='4' fill='{color}' stroke='{theme['surface']}' stroke-width='2'/>"
            for x, y in points
        ]
    return page(width, height, title, subtitle, body, theme)


def bars(rows: list[tuple[str, str, float]], title: str, subtitle: str, unit: str, mode: int) -> str:
    """One bar for each (group, setup, value), with its value at the end."""
    theme = [*THEMES.values()][mode]
    names = [name for name in COLORS if name in {setup for _, setup, _ in rows}]
    width, left, right = 760, 24, 110
    most = max(value for *_, value in rows)
    body, y, group = legend(names, mode, theme, 78), 100.0, ""
    for told, name, value in rows:
        if told != group and told:
            y += 26
            body.append(text(left, y, told, theme["text"], 13, weight=600))
            group, y = told, y + 10
        length = max(3.0, value / most * (width - left - right))
        curve = min(4.0, length / 2)
        body.append(
            f"<path d='M{left},{y:.1f} h{length - curve:.1f} a{curve},{curve} 0 0 1 {curve},{curve} v{16 - 2 * curve} "
            f"a{curve},{curve} 0 0 1 -{curve},{curve} h-{length - curve:.1f} z' fill='{COLORS[name][mode]}'/>"
        )
        body.append(text(left + length + 8, y + 12.5, f"{written(value)} {unit}", theme["text"]))
        y += 18
    return page(width, int(y + 22), title, subtitle, body, theme)


def table(head: list[str], rows: list[list[str]]) -> str:
    return "\n".join(["| " + " | ".join(row) + " |" for row in [head, ["---", *["---:"] * (len(head) - 1)], *rows]])


def main() -> None:
    found = load()
    IMAGES.mkdir(exist_ok=True)
    core = "Requests per second, one processor core, PostgreSQL, Django's default middleware. Higher is better."
    held = {
        "row": "Read one row",
        "slow": "Wait 50 ms for the database",
        "several": "Five queries of 10 ms in one request",
    }
    peaks = {"row": "Read one row", "rows": "List 100 rows", "write": "Write in a transaction"}
    peaks |= {"slow": "One query of 50 ms", "several": "Five queries of 10 ms"}
    for mode, theme in enumerate(THEMES):
        graphs = {
            "slow": lines(found, "slow", POSTGRESQL, "A query that takes 50 ms", core, mode),
            "row": lines(found, "row", POSTGRESQL, "Read one row", core, mode),
            "times": bars(
                [(told, name, found[name]["times"][view]["p50"]) for view, told in held.items() for name in POSTGRESQL],
                "Response time",
                "Median, at the same number of requests per second for all. Lower is better.",
                "ms",
                mode,
            ),
            "threads": bars(
                [("", name, found[name]["most"]["slow"]["threads"]) for name in POSTGRESQL],
                "Threads of the server",
                "The most at one moment, with up to 500 clients and a query of 50 ms.",
                "threads",
                mode,
            ),
            "bare": bars(
                [
                    (told, name, max(found[name]["ramp"][view].values()))
                    for view, told in peaks.items()
                    for name in BARE
                ],
                "Without middleware",
                "The most requests per second, one processor core, PostgreSQL. Higher is better.",
                "/s",
                mode,
            ),
            "mysql": bars(
                [
                    (told, name, max(found[name]["ramp"][view].values()))
                    for view, told in peaks.items()
                    for name in MYSQL
                ],
                "MySQL",
                "The most requests per second, one processor core. Higher is better.",
                "/s",
                mode,
            ),
        }
        for name, drawn in graphs.items():
            (IMAGES / f"{name}-{theme}.svg").write_text(drawn)
    for names in (POSTGRESQL, BARE, MYSQL):
        print(
            table(
                ["Most requests per second", *names],
                [
                    [told, *(f"{max(found[name]['ramp'][view].values()):,.0f}" for name in names)]
                    for view, told in peaks.items()
                ],
            ),
            "\n",
        )
    for part in ("p50", "p95", "failed"):
        print(
            table(
                [f"{part}, ms", *COLORS],
                [
                    [told, *(written(found[name]["times"][view][part]) for name in COLORS)]
                    for view, told in held.items()
                ],
            ),
            "\n",
        )
    for part in ("threads", "memory", "connections"):
        print(
            table(
                [part, *COLORS],
                [
                    [told, *(f"{found[name]['most'][view][part]:.0f}" for name in COLORS)]
                    for view, told in peaks.items()
                ],
            ),
            "\n",
        )


if __name__ == "__main__":
    main()
