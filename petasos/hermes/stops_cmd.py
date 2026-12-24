"""List the conversations Petasos stopped, and lift one.

``hermes petasos stops`` and ``petasos stops`` run this. It is for a person in
a terminal: the guard asks about ``stops lift`` like any other way round
Petasos, so an agent cannot lift its own stop unasked.
"""

from __future__ import annotations

import argparse
import base64
import getpass
import time
from typing import TYPE_CHECKING, Any

from petasos.enforce.events import EventSpool
from petasos.enforce.stops import LIFTED, StopLine, add_stop_line, read_stops
from petasos.hermes.doctor_model import Check
from petasos.hermes.home import EVENTS_NAME, STOPS_NAME, display_path
from petasos.hermes.host import profile_secrets, session_rows
from petasos.hermes.invocation import command, quote_path
from petasos.hermes.settings import SESSION_ENV, secret_value

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path

# How long to wait for Hermes's session store. The list is complete without it.
_STORE_WAIT = 2.0


def lift_command(session_id: str, home: Path | None) -> str:
    """The command that lifts the stop of ``session_id``. ``home`` is named when given."""
    return command(
        f"stops lift {quote_path(session_id)}",
        registered=True,
        home=False if home is None else home,
    )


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
        lines.append("No conversation is stopped.")
    if found.skipped:
        lines.append(f"Lines that could not be read, and may name others: {found.skipped}")
    return "\n".join(lines) + "\n", 0


def lift_stop(home: Path, session_id: str) -> tuple[str, int]:
    """Let one conversation go on from a score of zero, and record who did it."""
    path = str(home / STOPS_NAME)
    try:
        if session_id not in read_stops(path).stopped:
            listing = command("stops", registered=True)
            return (
                f"No stopped conversation has the id {_shown(session_id)}. List them: {listing}\n"
            ), 2
        who = _who()
        add_stop_line(path, session_id, StopLine(LIFTED, time.time(), who))
    except OSError as exc:
        return f"The stop could not be lifted: {exc.strerror}\n", 2
    text = (
        f"Lifted. The conversation {_shown(session_id)} can go on, and its risk score "
        "starts at zero. What stopped it is still in its history.\n"
    )
    if not _record(home, session_id, who):
        text += "This could not be written to the activity record.\n"
    return text, 0


def stops_check(home: Path) -> Check | None:
    """The doctor line about kept stops, or ``None`` when there is nothing to say."""
    path = home / STOPS_NAME
    try:
        found = read_stops(str(path))
        if path.exists():
            with path.open("ab"):
                pass
    except OSError as exc:
        return Check(
            id="stops",
            status="warn",
            summary=f"The list of stopped conversations cannot be used: {exc.strerror}.",
            meaning="A conversation Petasos stopped can go on after Hermes restarts.",
            next_step=f"Make {display_path(path)} a file this account can read and write.",
        )
    if found.skipped:
        return Check(
            id="stops",
            status="warn",
            summary=f"Lines of the list of stopped conversations not read: {found.skipped}.",
            meaning="A conversation named only there can go on after Hermes restarts.",
            next_step=f"See which are known: {command('stops', registered=True)}",
        )
    if not found.stopped:
        return None
    return Check(
        id="stops",
        status="info",
        summary=f"Conversations stopped until a person lifts the stop: {len(found.stopped)}.",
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
                row = row_of(key) or row_of(line.session or key)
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
