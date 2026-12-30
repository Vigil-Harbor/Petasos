"""Real Hermes: a scheduled job that would send a key to a chat, and what Try it says of it."""

from __future__ import annotations

import json
from pathlib import Path

from tests.hermes_host.client import Sandbox, call
from tests.hermes_host.marks import requires_hermes_sandbox

pytestmark = requires_hermes_sandbox

_HARNESS = Path(__file__).resolve().parent / "chat_job_harness.py"


def test_a_job_that_would_send_a_key_to_a_chat_is_blocked_as_try_it_says(
    installed: Sandbox,
) -> None:
    report = call(installed, {}, harness=_HARNESS, timeout=180)
    for session, jobs in report["live"].items():
        for delivery, job in jobs.items():
            print(session, delivery, job)
    for delivery, page in report["page"].items():
        print("page", delivery, page)

    for session, jobs in report["live"].items():
        for delivery, job in jobs.items():
            stopped = session != "terminal" and delivery != "local"
            assert job["let_through"] is not stopped, (session, delivery, job)
            page = report["page"][delivery]
            if stopped:
                assert job["recorded"] == ["quarantine"], (session, delivery, job)
                assert page["outcome"]["code"] == "block", page
                assert json.loads(job["answer"])["error"] == page["message"]
            else:
                assert job["recorded"] == ["noticed_in_call"], (session, delivery, job)
                # The page answers for a chat, and names the terminal when that differs.
                assert "Noticed, not stopped" in " ".join(page["outcome"].values()), page
