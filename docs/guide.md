# Guide

## Transactions

Django's `transaction.atomic` only works in synchronous code. `atomic` is a subclass of it that also works with
`async with`, and as a decorator on an `async def`:

```{.python notest}
from django_async_db import atomic


async def move(book, author):
    async with atomic():
        book.author = author
        await book.asave()
        await author.arefresh_from_db()


@atomic
async def add_two():
    await Book.objects.acreate(title="Dune")
    await Book.objects.acreate(title="Emma")
```

`using`, `savepoint`, `durable`, nested blocks and `transaction.on_commit` are as in Django.

## Queries at the same time

Outside of a transaction, each query has its own connection, so those of `asyncio.gather` run at the same time:

```{.python notest}
authors, books = await asyncio.gather(Author.objects.acount(), Book.objects.acount())
```

Within a transaction there is one connection. The tasks started inside are part of the transaction, and their queries run
one after the other. Such a task cannot open a nested `atomic`: the savepoints of several tasks would mix.

As two queries may use two connections, what `SET` changes does not last until the next query, unless both are in a
transaction.

## Reading by parts

`aiterator` keeps its connection until the last row, or until you leave the loop. When it starts within a transaction, it
has to end there too: the server closes its cursor with the transaction, and the next part is then an error.

## Requests that are cancelled

A task can be cancelled at any moment: a client that leaves, `asyncio.timeout`, the end of a `TaskGroup`. Its transaction
is then rolled back, and its connection is closed instead of going back to the pool, as it may be in the middle of a
query. If the task is cancelled while the server commits, the transaction may be written or not, but never in part.

## Synchronous code that uses the ORM

An ASGI server handles many requests in one thread, and each `await` lets it serve another one. A function defined with
`def` cannot do this, so Django raises `SynchronousOnlyOperation` when one runs a query from async code:

```{.python notest}
def compute_total(order):
    return sum(line.price for line in order.lines.all())


async def show_total(request):
    order = await Order.objects.aget(id=1)
    total = compute_total(order)  # SynchronousOnlyOperation
```

The best solution is to write the function with `async def` and the async API. When you cannot, for example because it
belongs to a library, there are two ways to call it:

| | Where the function runs | Use it for |
| --- | --- | --- |
| `await run_sync(compute_total, order)` | on the event loop, paused at each query | functions that mostly run queries |
| `await sync_to_async(compute_total)(order)` | in a worker thread | HTTP calls, files, heavy computation |

```{.python notest}
from django_async_db import run_sync

total = await run_sync(compute_total, order)
```

Inside `atomic`, the queries of both are part of the transaction.

## Code that blocks

An event loop does one thing at a time. Sync code that runs on it lets it go during its queries only. If it does
something else that is slow, such as an HTTP request or a long calculation, no other request is answered meanwhile.

This is true of a function called with `run_sync`, and also of your own code that Django calls: `asave()` runs your
`save()` and the receivers of your signals.

In development, a warning tells you. This view:

```{.python notest title="views.py" linenums="47"}
def _slow():
    time.sleep(0.3)  # stands for an HTTP call
    return Book.objects.count()


async def slow(request):
    """What not to do: see the warning in the terminal."""
    return JsonResponse({"books": await run_sync(_slow)})
```

logs this:

```text
bookshop.views._slow, called at /example/bookshop/views.py:54 in slow, blocked the event loop for 301 ms: no other
request was answered meanwhile. It waited for something that is not a query, such as an HTTP call, a file or a sleep, at
/example/bookshop/views.py:48 in _slow (processor time: 1 ms). Call it, or its slow part, with sync_to_async, which
takes a thread.
```

To fix it, give the slow code a thread:

```{.python notest}
from asgiref.sync import sync_to_async

books = await sync_to_async(_slow)()
await sync_to_async(book.save)()  # instead of `await book.asave()`
```

The warning is on when `DEBUG` is, for 100 ms or more. The setting `ASYNC_DB_BLOCKING_LIMIT` changes this:

```{.python notest title="settings.py"}
ASYNC_DB_BLOCKING_LIMIT = 0.5  # seconds, in production too
ASYNC_DB_BLOCKING_LIMIT = None  # never
```

It is a message of the logger `django_async_db`, of level `WARNING`. With `DEBUG`, a thread looks at the event loop a few
times within the limit, to find the line that blocks. Without `DEBUG` there is no such thread: the message has the
function and the line that called it, not the one that blocks.

It does not see what your `async def` functions do outside of the ORM: the debug mode of asyncio does.

## Tests

Django's `TestCase` opens a transaction with the sync driver before each test. The async code of the test joins it, so it
uses threads, and nothing of the async driver is tested. Use `TransactionTestCase` for that.
