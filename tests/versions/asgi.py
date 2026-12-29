"""What an ASGI server does with a request."""

import asyncio
from typing import Any, NamedTuple

from django.core.asgi import get_asgi_application


class Answer(NamedTuple):
    status: int
    headers: dict[str, str]
    body: str


async def send_to(app: Any, path: str, leaves: asyncio.Event | None = None) -> Answer:
    """`leaves`: the client goes away when it is set."""
    sent: list[dict[str, Any]] = []
    asked = iter([{"type": "http.request", "body": b""}])

    async def receive() -> dict[str, Any]:
        for message in asked:
            return message
        await (leaves or asyncio.Event()).wait()
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    path, _, query = path.partition("?")
    scope = {"type": "http", "method": "GET", "path": path, "query_string": query.encode(), "headers": []}
    await app(scope, receive, send)
    if not sent:
        return Answer(0, {}, "")
    headers = {name.decode(): value.decode() for name, value in sent[0]["headers"]}
    return Answer(sent[0]["status"], headers, b"".join(one.get("body", b"") for one in sent[1:]).decode())


def ask(path: str) -> Answer:
    return asyncio.run(send_to(get_asgi_application(), path))
