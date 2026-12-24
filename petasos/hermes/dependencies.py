"""Edit the petasos requirement in a plugin's dependency list.

Hermes installs that list into the environment it runs. The edit keeps the
version specifier and every other requirement, and only changes the extras
on the petasos requirement.
"""

from __future__ import annotations

import json
import re
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from petasos.hermes.doctor_support import install_command
from petasos.hermes.file_write import atomic_write
from petasos.hermes.target import profile_home
from petasos.scanners.model_store import ModelBusyError, model_lock

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

_DEPENDENCIES = re.compile(r"(?m)^dependencies\s*=\s*\[.*\]\s*$")
_NAME = "petasos"
_BUSY = (
    "Another command is installing Petasos or changing its scanners for this Hermes. "
    "Nothing was changed. Wait for it to finish, which can take several minutes, then run"
)


class ChangeBlocked(Exception):
    """Why a change did not start. The sentence ends where the command to run goes."""


@contextmanager
def change_lock(home: Path) -> Iterator[None]:
    """One change at a time to the packages of this Hermes, or ``ChangeBlocked``.

    All its profiles share one environment and one folder of wheels. Two
    changes at once would each put back a list as they found it, or remove the
    wheel the other is about to name. A profile that is a link can be changed
    from the home it leads to as well, so that home is locked with this one.
    The file is not in a plugin's folder, where a new file makes Hermes build
    its environment again.
    """
    with ExitStack() as stack:
        roots = {profile_home(each, "default").resolve() for each in (home, home.resolve())}
        for root in sorted(roots):
            path = root / "petasos-scanners.lock"
            try:
                stack.enter_context(model_lock(path, timeout=0))
            except ModelBusyError as exc:
                raise ChangeBlocked(_BUSY) from exc
            except OSError as exc:
                detail = " ".join(str(exc).splitlines())
                raise ChangeBlocked(
                    f"Nothing was changed. Petasos uses the file {path} to keep two changes "
                    f"from running at once, and it could not ({detail}). Put that right, then run"
                ) from exc
        yield


@dataclass(frozen=True, slots=True)
class DependencyEdit:
    """What a change to the petasos requirement did.

    ``changed`` is false when the extras were already as requested.
    ``extras`` is the list after the edit. ``summary`` is the sentence to print.
    """

    changed: bool
    extras: tuple[str, ...]
    summary: str


def set_extra(project: Path, extra: str, *, label: str, present: bool) -> DependencyEdit:
    """Add or remove ``extra`` on the petasos requirement in ``project``.

    Raises ``ValueError`` when the file has no one-line dependency list, or
    that list does not name Petasos. The message is the sentence to print.
    """
    try:
        text = project.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise ValueError(f"The plugin's dependency list could not be read ({exc}).") from exc
    matches = list(_DEPENDENCIES.finditer(text))
    if len(matches) != 1:
        raise ValueError(
            "The plugin's dependency list is not on one line, so it was left unchanged. "
            f"Run {install_command(project.parents[2])} to write it again."
        )
    line = matches[0].group(0)
    specs = _specs(line)
    index = _petasos_index(specs)
    if index is None:
        raise ValueError(
            "The plugin's dependency list does not name Petasos, so nothing was added. "
            f"Run {install_command(project.parents[2])}, then this command."
        )
    name, extras, specifier = _split(specs[index])
    wanted = list(extras)
    if present:
        if extra not in wanted:
            wanted.append(extra)
        summary = (
            f"{label} was added to the plugin's dependency list."
            if extra not in extras
            else f"{label} was already in the plugin's dependency list."
        )
    else:
        wanted = [item for item in wanted if item != extra]
        summary = (
            f"{label} was removed from the plugin's dependency list."
            if extra in extras
            else f"{label} was not in the plugin's dependency list."
        )
    if wanted == list(extras):
        return DependencyEdit(changed=False, extras=extras, summary=summary)
    specs[index] = _join(name, wanted, specifier)
    replacement = "dependencies = [" + ", ".join(json.dumps(item) for item in specs) + "]"
    updated = text[: matches[0].start()] + replacement + text[matches[0].end() :]
    if updated != text:
        try:
            atomic_write(project, updated.encode("utf-8"))
        except (OSError, UnicodeError) as exc:
            detail = " ".join(str(exc).splitlines())
            raise ValueError(
                f"The plugin's dependency list could not be saved ({detail})."
            ) from exc
    return DependencyEdit(
        changed=updated != text,
        extras=tuple(wanted),
        summary=summary,
    )


def petasos_requirement(project: Path) -> tuple[tuple[str, ...], str] | None:
    """The extras and version specifier of the petasos requirement, if it is listed."""
    try:
        text = project.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    matches = list(_DEPENDENCIES.finditer(text))
    if len(matches) != 1:
        return None
    try:
        specs = _specs(matches[0].group(0))
    except ValueError:
        return None
    index = _petasos_index(specs)
    if index is None:
        return None
    _name, extras, specifier = _split(specs[index])
    return extras, specifier


def _specs(line: str) -> list[str]:
    start = line.index("[")
    end = line.rindex("]")
    try:
        value = json.loads(line[start : end + 1])
    except json.JSONDecodeError as exc:
        raise ValueError(
            "The plugin's dependency list could not be read, so it was left unchanged."
        ) from exc
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError(
            "The plugin's dependency list could not be read, so it was left unchanged."
        )
    return list(value)


def _petasos_index(specs: list[str]) -> int | None:
    for index, spec in enumerate(specs):
        name, _extras, _specifier = _split(spec)
        if name.casefold() == _NAME:
            return index
    return None


def _split(spec: str) -> tuple[str, tuple[str, ...], str]:
    text = spec.strip()
    index = 0
    while index < len(text) and (text[index].isalnum() or text[index] in "._-"):
        index += 1
    name = text[:index]
    while index < len(text) and text[index] in " \t":
        index += 1
    extras: tuple[str, ...] = ()
    if index < len(text) and text[index] == "[":
        end = text.index("]", index)
        extras = tuple(part.strip() for part in text[index + 1 : end].split(",") if part.strip())
        index = end + 1
    return name, extras, text[index:]


def _join(name: str, extras: list[str], specifier: str) -> str:
    bracket = "" if not extras else "[" + ",".join(extras) + "]"
    return f"{name}{bracket}{specifier}"
