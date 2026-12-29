"""Change one Petasos setting through Hermes's writer.

``petasos config set`` and ``hermes petasos config set`` both call
:func:`set_one`. A value that would leave Semgrep turned on is refused
before anything is written.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from petasos.config.layers import LEVEL_NAMES, ROLE_NAMES, Resolved, resolve
from petasos.config.moves import MOVES, PROFILE_TO_ROLE, old_setting_advice
from petasos.config.schema import ConfigError, FieldInfo, leaves, to_mapping
from petasos.config.sections import PetasosConfig
from petasos.hermes import semgrep_host
from petasos.hermes.dashboard.catalog import combine, stored_document
from petasos.hermes.dashboard.changes import saved_message
from petasos.hermes.dashboard.values import copy_tree
from petasos.hermes.doctor_settings import old_settings_check
from petasos.hermes.doctor_support import (
    at_path,
    install_command,
    migrate_command,
    read_config,
    use_home,
)
from petasos.hermes.invocation import command, quote_path
from petasos.hermes.settings import (
    PLUGIN_ID,
    pinned_refusal,
    pinned_settings,
    profile_binding,
    write_settings,
)

if TYPE_CHECKING:
    from pathlib import Path

_TOP = frozenset({"enabled", "role", "level"})


def set_one(home: Path, path: str, raw: str) -> tuple[str, int]:
    """Set ``path`` to ``raw`` in ``home`` and return the text and exit status."""
    plugin = home / "plugins" / PLUGIN_ID
    if not (plugin / "plugin.yaml").is_file():
        return (
            "The Petasos plugin is not installed for this profile, so there is no "
            "settings file to change.\n"
            f"Next: {install_command(home)}\n",
            2,
        )
    if pinned_settings() is not None:
        return pinned_refusal() + "\n", 2
    kind, settings = profile_binding(home / "config.yaml")
    if kind == "broken":
        return ("The settings file could not be read, so nothing was changed.\n", 2)
    document = stored_document(settings if isinstance(settings, Mapping) else {})
    if path not in _TOP and _field(path) is None:
        return _unknown(home, document, path, raw.strip()) + "\n", 2
    try:
        value = _coerce(path, raw)
    except ValueError as exc:
        return str(exc) + "\n", 2
    before = _resolved_or_none(document)
    after = _accepted(document, before, path, value)
    if isinstance(after, str):
        return after + "\n", 2
    # Only this setting. Hermes keeps the others, and one nobody has chosen yet
    # must not look chosen: the old section may still hold it.
    payload = {path: value} if path in _TOP else {"overrides": _nest(path, value)}
    try:
        with use_home(home):
            write_settings(payload, plugin_dir=plugin)
    except Exception as exc:
        return (
            "Hermes did not store the settings. "
            f"{exc} "
            "This command does not edit the config file itself.\n"
        ), 2
    return saved_message(before, after) + "\n", 0


def _resolved_or_none(document: Mapping[str, Any]) -> Resolved | None:
    try:
        return resolve(document)
    except ConfigError:
        return None


def _accepted(
    document: dict[str, Any], before: Resolved | None, path: str, value: object
) -> Resolved | str:
    """The settings with ``path`` set to ``value``, or why they cannot be stored."""
    try:
        after = resolve(_apply(document, path, value))
    except ConfigError as exc:
        where, message = exc.errors[0]
        where = where.removeprefix("overrides.")
        if where == path:
            return message
        now = None if before is None else at_path(to_mapping(before.config), where)
        shown = ", ".join(f"{k} {v}" for k, v in now.items()) if isinstance(now, dict) else ""
        return (
            f"{path} cannot be {value} yet. {where} {message}."
            + (f" They are now: {shown}." if shown else "")
            + " Change the others first."
        )
    blocked = semgrep_host.save_refusal(
        None if before is None else semgrep_host.semgrep_enabled(before.config),
        semgrep_host.semgrep_enabled(after.config),
    )
    return after if blocked is None else blocked


def _apply(document: dict[str, Any], path: str, value: object) -> dict[str, Any]:
    if path in _TOP:
        return combine(document, {path: value})
    return combine(document, {"overrides": _nest(path, value)})


def _coerce(path: str, raw: str) -> object:
    text = raw.strip()
    if path == "enabled":
        return _bool(text, path)
    if path == "role":
        return _choice(text, ROLE_NAMES, path)
    if path == "level":
        return _choice(text, LEVEL_NAMES, path)
    field = _field(path)
    if field is None:
        raise ValueError(f"There is no setting named {path}.")
    if field.type_name == "bool":
        return _bool(text, path)
    if field.type_name == "int":
        return _int(text, path)
    if field.type_name == "float":
        return _float(text, path)
    if field.type_name == "choice":
        names = tuple(str(choice) for choice in (field.choices or ()))
        return _choice(text, names, path)
    if field.type_name == "str":
        if text == "" and not field.nullable:
            raise ValueError(f"{field.label} needs a value.")
        return text
    raise ValueError(f"Set {field.label} in Settings. This command changes one simple value.")


def _unknown(home: Path, document: dict[str, Any], path: str, text: str) -> str:
    """Say there is no such setting, and where a 0.5 name went."""
    missing = f"There is no setting named {path}."
    move = next((move for move in MOVES if move.old == path), None)
    if move is None or move.path is None or move.kind not in {"leaf", "role"}:
        advice = old_setting_advice(path, document=True)
        return missing if advice is None else f"{missing} {advice}"
    if move.kind == "role":
        text = PROFILE_TO_ROLE.get(text, text)
    missing += f" Since 0.6 it is {move.path}."
    try:
        value = _coerce(move.path, text)
    except ValueError as exc:
        return f"{missing} {exc}"
    after = _accepted(document, _resolved_or_none(document), move.path, value)
    if isinstance(after, Resolved):
        return f"{missing}\nNext: {command(f'config set {move.path} {quote_path(text)}')}"
    if old_settings_check(read_config(home / "config.yaml")[0], home) is None:
        return f"{missing} {after}"
    return (
        f"{missing} {after} The old petasos: section still holds settings from 0.5, "
        f"and this converts them together.\nNext: {migrate_command(home)}"
    )


def _field(path: str) -> FieldInfo | None:
    for row in leaves(PetasosConfig):
        if row.path == path:
            return row
    return None


def _bool(text: str, path: str) -> bool:
    if text.casefold() == "true":
        return True
    if text.casefold() == "false":
        return False
    raise ValueError(f"{path} is true or false.")


def _choice(text: str, names: tuple[str, ...], path: str) -> str:
    if text in names:
        return text
    listed = ", ".join(names)
    raise ValueError(f"{path} must be one of: {listed}.")


def _int(text: str, path: str) -> int:
    try:
        number = int(text)
    except ValueError as exc:
        raise ValueError(f"{path} needs a whole number.") from exc
    return number


def _float(text: str, path: str) -> float:
    try:
        number = float(text)
    except ValueError as exc:
        raise ValueError(f"{path} needs a number.") from exc
    return number


def _nest(path: str, value: object) -> dict[str, Any]:
    parts = tuple(part for part in path.split(".") if part)
    if not parts or any(part == "" for part in path.split(".")):
        raise ValueError("Name the setting to change.")
    node: dict[str, Any] = {}
    cursor = node
    for part in parts[:-1]:
        child: dict[str, Any] = {}
        cursor[part] = child
        cursor = child
    cursor[parts[-1]] = copy_tree(value)
    return node
