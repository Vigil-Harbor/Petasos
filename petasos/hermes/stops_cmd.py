"""List the conversations Petasos stopped, and lift one.

``hermes petasos stops`` and ``petasos stops`` run this. It is for a person in
a terminal: the guard asks about ``stops lift`` like any other way round
Petasos, and the command refuses when Hermes ran it for an agent.
"""

from __future__ import annotations

import argparse
import base64
import getpass
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from petasos.enforce.events import EventSpool
from petasos.enforce.stops import StopLine, lift, read_stops
from petasos.hermes.doctor_model import Check
from petasos.hermes.home import EVENTS_NAME, STOPS_NAME, display_path
from petasos.hermes.host import profile_secrets, session_rows
from petasos.hermes.invocation import command
from petasos.hermes.settings import SESSION_ENV, secret_value
from petasos.session.stop_paths import stops_lock_path

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

# How long to wait for Hermes's session store. The list is complete without it.
_STORE_WAIT = 2.0


# Hermes gives these to every command and script that an agent runs, and to no
# terminal of a person. An agent that clears them is not seen here.
_AGENT_MARKS = (
    "HERMES_SESSION_ID",
    "HERMES_SESSION_KEY",
    "HERMES_RPC_SOCKET",
    "HERMES_RPC_DIR",
)


def run_by_agent() -> bool:
    """True when Hermes started this command for an agent, as far as its marks show."""
    return any(os.environ.get(name) for name in _AGENT_MARKS)


def list_stops(home: Path) -> tuple[str, int]:
    """Every stopped conversation: its id, when, and where it began. Never its text."""
    try:
        found = read_stops(str(home / STOPS_NAME))
    except OSError as exc:
        return f"The list of stopped conversations could not be read: {exc.strerror}\n", 2
    lines = []
    if found.stopped:
        about = _about(home, found.stopped)
        lines.append("Stopped conversations, the newest first:")
        for key, line in reversed(found.stopped.items()):
            lines.append(f"  {_shown(key)}  stopped {_when(line.at)}{about.get(key, '')}")
        lines.append(f"To let one go on: {command('stops lift', registered=True)} <id>")
    else:
        lines.append(f"No conversation is stopped in {display_path(home)}.")
    if found.skipped:
        lines.append(
            f"Lines that could not be read, so a stop on one does not hold: {found.skipped}"
        )
    return "\n".join(lines) + "\n", 0


def lift_stop(home: Path, session_id: str) -> tuple[str, int]:
    """Let one conversation go on from a score of zero, and record who did it."""
    if run_by_agent():
        return (
            "Not lifted. Hermes started this command for an agent, and only a person lifts a "
            "stop. If you are one, run it in a terminal that Hermes did not open.\n"
        ), 2
    path = str(home / STOPS_NAME)
    try:
        who = _who()
        # Looked at first, so that a wrong id leaves no file behind.
        known = session_id in read_stops(path).stopped
        if not (known and lift(path, session_id, time.time(), who)):
            listing = command("stops", registered=True)
            return (
                f"No stopped conversation has the id {_shown(session_id)}. List them: {listing}\n"
            ), 2
    except OSError as exc:
        return f"The stop could not be lifted: {exc.strerror}\n", 2
    text = (
        f"Lifted. The conversation {_shown(session_id)} can go on, and its risk score "
        "starts at zero. What stopped it is still in its history.\n"
    )
    if not _record(home, session_id, who):
        text += "This could not be written to the activity record.\n"
    return text, 0


def stops_check(home: Path, limit: int | None = None) -> Check | None:
    """The doctor line about kept stops, or ``None`` when there is nothing to say.

    ``limit`` is ``sessions.max_tombstones``, when the settings could be read.
    """
    path = home / STOPS_NAME
    readable = False
    try:
        found = read_stops(str(path))
        readable = True
        for used in (path, Path(stops_lock_path(os.path.abspath(path)))):
            if used.exists():
                with used.open("ab"):
                    pass
    except OSError as exc:
        return Check(
            id="stops",
            status="warn",
            summary=f"The list of stopped conversations cannot be used: {exc.strerror}.",
            meaning=(
                "New stops cannot be saved, and saved stops cannot be lifted."
                if readable
                else "The stops in it do not hold after Hermes restarts, and new ones are lost."
            ),
            next_step=f"Make {display_path(path)} a file this account can read and write.",
        )
    if found.skipped:
        return Check(
            id="stops",
            status="warn",
            summary=(
                f"The list of stopped conversations is damaged. Lines not read: {found.skipped}."
            ),
            meaning="A stop on such a line does not hold: that conversation can go on.",
            next_step=(
                f"See which stops hold: {command('stops', registered=True)}. Then repair or "
                f"remove the damaged lines in {display_path(path)}."
            ),
        )
    if not found.stopped:
        return None
    more = ""
    if limit is not None and len(found.stopped) > limit:
        more = (
            f"That is more than the {limit} that sessions.max_tombstones allows. "
            "All of them are kept, and only a lift takes one off the list."
        )
    return Check(
        id="stops",
        status="info",
        summary=f"Conversations stopped until a person lifts the stop: {len(found.stopped)}.",
        meaning=more,
        next_step=f"List them: {command('stops', registered=True)}",
    )


def add_stops_parser(sub: Any, target_flags: Callable[[argparse.ArgumentParser], None]) -> None:
    """Add ``stops`` and ``stops lift`` to a command's subparsers."""
    text = "List the conversations Petasos stopped, or let one go on."
    stops = sub.add_parser("stops", help=text, description=text)
    target_flags(stops)
    actions = stops.add_subparsers(dest="stops_command")
    lift_text = "Let one stopped conversation go on. Its risk score starts at zero."
    # Without this, ``stops --home X lift`` would forget the home.
    lift = actions.add_parser(
        "lift", help=lift_text, description=lift_text, argument_default=argparse.SUPPRESS
    )
    lift.add_argument("id", help="The conversation's id, as the list shows it.")
    target_flags(lift)


def _record(home: Path, session_id: str, who: str) -> bool:
    secret = _signing_secret(home)
    by = f"by {who} " if who else ""
    return EventSpool(str(home / EVENTS_NAME), secret=secret).emit(
        {
            "event_type": "stop_lifted",
            "session_id": session_id,
            "by": who,
            "reason": f"lifted {by}with the stops lift command",
        }
    )


def _signing_secret(home: Path) -> bytes | None:
    """The key the plugin signs its events with, when Hermes answers for it."""
    raw = secret_value(profile_secrets(home) or {}, SESSION_ENV)
    try:
        return base64.b64decode(raw, validate=True) if raw else None
    except ValueError:
        return None


def _who() -> str:
    try:
        return getpass.getuser()
    except Exception:
        return ""


def _about(home: Path, stopped: Mapping[str, StopLine]) -> Mapping[str, str]:
    """Where and when each conversation began, as far as Hermes's store says."""
    about: dict[str, str] = {}
    try:
        with session_rows(str(home), _STORE_WAIT) as row_of:
            for key, line in stopped.items():
                row = next((r for name in (key, *line.sessions) if (r := row_of(name))), {})
                source, began = row.get("source"), row.get("started_at")
                if isinstance(source, str) and source:
                    about[key] = f", from {_shown(source)}"
                if isinstance(began, int | float) and not isinstance(began, bool):
                    about[key] = about.get(key, "") + f", begun {_when(began)}"
    except Exception:
        # The list is still right without this.
        return about
    return about


def _shown(text: str) -> str:
    """``text`` on one line, with no character that could move the cursor."""
    return "".join(c if c.isprintable() else "?" for c in text)


def _when(seconds: float) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(seconds))
    except (OverflowError, ValueError, OSError):
        return "at an unknown time"
