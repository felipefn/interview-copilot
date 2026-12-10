+++
title = "Python asyncio and Concurrency"
source = "https://docs.python.org/3.12/library/asyncio-task.html"
version = "Python 3.12; TaskGroup and asyncio.timeout introduced in 3.11"
verified = "2026-12-09"
+++

# Python asyncio and Concurrency

## Choosing an execution model

`asyncio` schedules coroutines cooperatively on the event loop. Creating a coroutine does not schedule it. Await it, put it in a task group, or keep a reference to an explicitly created task. Use asynchronous clients for concurrent I/O. Use `asyncio.to_thread` for a blocking I/O API without an async equivalent. In standard CPython 3.12, CPU-bound Python bytecode generally needs processes for parallel work, while native extensions that release the GIL can behave differently.

## Structured concurrency and flow control

A `TaskGroup` waits for its member tasks and cancels siblings when a task raises an exception other than cancellation. Handle applicable grouped errors at the owning boundary and use `finally` for resource cleanup. Use a bounded queue and a fixed worker pool for a large input stream. A semaphore caps active operations but can still leave many allocated tasks if all inputs eagerly create one task each.

```python
import asyncio

async def fetch_pair(client, first, second):
    async with asyncio.timeout(2):
        async with asyncio.TaskGroup() as pending:
            a = pending.create_task(client.get(first))
            b = pending.create_task(client.get(second))
    return a.result(), b.result()
```

## Cancellation, deadlines, and tests

Cancellation is cooperative and normally surfaces at an await point. Preserve `CancelledError` after cleanup so enclosing timeouts and task groups behave correctly. Cancelling an await on a thread-backed operation may leave the thread's function running. Use client timeouts and explicit teardown, and pass an overall deadline to nested calls. In tests, block on events to force cancellation or timeout, verify sibling cleanup and queue limits, and check that no tasks or sessions remain after shutdown.
