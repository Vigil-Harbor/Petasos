"""A route added to one throwaway home's copy of the dashboard API.

It answers with Hermes's own reading of whether a person is in the conversation, taken
inside the dashboard's process: in the request, in a new thread, and in every worker
thread a Try it check can have used.
"""

import asyncio
import importlib
import threading
import time
from typing import Any


def add_to(router: Any) -> None:
    async def person_probe() -> dict[str, Any]:
        read = importlib.import_module("tools.approval_context")._is_interactive_cli

        def in_a_worker() -> bool:
            time.sleep(0.02)  # so that each worker thread takes a turn
            return bool(read())

        fresh: list[bool] = []
        thread = threading.Thread(target=lambda: fresh.append(bool(read())))
        thread.start()
        workers = await asyncio.gather(*(asyncio.to_thread(in_a_worker) for _ in range(64)))
        thread.join()
        return {"request": bool(read()), "thread": fresh[0], "workers": sorted(set(workers))}

    router.add_api_route("/person-probe", person_probe, methods=["GET"])
