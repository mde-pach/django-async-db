"""
Requests that leave on time, whether the ones before were answered or not: `python load.py path rate seconds`.

The time of a request counts from when it should have left. A tool whose clients wait for their answer sends less when
the server is slow, and so hides the slowest answers.
"""

import asyncio
import json
import sys
import time

path, rate, seconds = sys.argv[1], int(sys.argv[2]), float(sys.argv[3])
ASK = f"GET {path} HTTP/1.1\r\nHost: server\r\n\r\n".encode()
free: list[tuple[asyncio.StreamReader, asyncio.StreamWriter]] = []
waits: list[float] = []
failed = 0


async def ask(due: float) -> None:
    global failed
    try:
        async with asyncio.timeout(10):
            reader, writer = free.pop() if free else await asyncio.open_connection("server", 8000)
            writer.write(ASK)
            head = (await reader.readuntil(b"\r\n\r\n")).lower()
            if b"content-length:" in head:
                await reader.readexactly(int(head.split(b"content-length:")[1].split(b"\r\n")[0]))
            else:  # in chunks, without `CommonMiddleware`
                await reader.readuntil(b"\r\n0\r\n\r\n")
        free.append((reader, writer))
        if b" 200 " not in head[:15]:
            raise OSError(head[:15])
        waits.append(1000 * (time.perf_counter() - due))
    except (OSError, TimeoutError, asyncio.IncompleteReadError):
        failed += 1


async def main() -> None:
    free.extend(await asyncio.gather(*(asyncio.open_connection("server", 8000) for _ in range(20))))
    start = time.perf_counter() + 0.1
    async with asyncio.TaskGroup() as group:
        for number in range(int(rate * seconds)):
            due = start + number / rate
            if (left := due - time.perf_counter()) > 0:
                await asyncio.sleep(left)
            group.create_task(ask(due))


asyncio.run(main())
waits.sort()
at = {f"p{part}": waits[int(len(waits) * part / 100)] if waits else None for part in (50, 95, 99)}
print(json.dumps({**at, "answers": len(waits), "failed": failed}))
