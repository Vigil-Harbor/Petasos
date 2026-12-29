"""Show, and optionally store, the settings an old ``petasos:`` section becomes.

The old section is never deleted. Secret values are never printed and never
written: the library migration drops them and names the environment variable.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from petasos.config.layers import resolve
from petasos.config.migrate import Migration, migrate
from petasos.config.schema import ConfigError, merge
from petasos.hermes import semgrep_host
from petasos.hermes.doctor_support import install_command, join_reasons, use_home
from petasos.hermes.host import managed_keys, profile_secrets
from petasos.hermes.invocation import command
from petasos.hermes.settings import (
    HASH_ENV,
    PLUGIN_ID,
    SESSION_ENV,
    pinned_refusal,
    pinned_settings,
    profile_binding,
    secret_value,
    write_settings,
)

if TYPE_CHECKING:
    from pathlib import Path

_INTENTIONAL = (
    "does not change a scan result",
    "is not a setting",
    "was removed",
    "were not applied",
    "disabled wins",
    "does not start asking",
    "which is already set",
)


@dataclass(frozen=True, slots=True)
class MigrateResult:
    """Text to print and the exit status. Nothing was written when ``wrote`` is false."""

    text: str
    exit_code: int
    wrote: bool


def migrate_profile(
    home: Path,
    *,
    home_reason: str,
    write: bool,
    proceed: bool,
) -> MigrateResult:
    """Show the migration for ``home``. ``write`` stores it through Hermes."""
    loaded = _load_section(home)
    if isinstance(loaded, str):
        return MigrateResult(
            text=_absent_text(home, home_reason, loaded),
            exit_code=_absent_code(loaded),
            wrote=False,
        )
    try:
        result = migrate(loaded)
    except ConfigError as exc:
        return MigrateResult(
            text=(
                f"The old petasos: section in {home / 'config.yaml'} could not be converted.\n"
                f"{exc}\n"
            ),
            exit_code=2,
            wrote=False,
        )
    stored = _stored(home)
    merged = carry_over(result.settings, stored)
    result = replace(result, settings=merged, notes=(*result.notes, *_kept(result, merged)))
    lost = _only_here(home, loaded)
    problems = (
        *migration_problems(result),
        *(note for note in result.notes if note.partition(" ")[0] in lost),
    )
    body = _render(home, home_reason, result, problems)
    if not write:
        body += (
            "\nNothing was written. Add --write to store these settings through Hermes.\n"
            "The old petasos: section is left as it is either way.\n"
        )
        return MigrateResult(text=body, exit_code=0, wrote=False)
    if not _accepted(merged):
        body += (
            "\nNothing was written. Petasos does not accept the settings as they are, and the "
            "reason is listed above. Correct or remove that value in the old petasos: section "
            f"of {home / 'config.yaml'}, then run this command again.\n"
        )
        return MigrateResult(text=body, exit_code=2, wrote=False)
    if problems and not proceed:
        body += (
            "\nNothing was written. The conversion left some of the old section out, "
            "and those items are listed above. Read them, then run the same command "
            "with --write --proceed to store everything else.\n"
        )
        return MigrateResult(text=body, exit_code=2, wrote=False)
    done, store_message = _store(home, result, stored)
    body += "\n" + store_message + "\n"
    if done:
        save = (
            f"It holds {' and '.join(lost)}, saved nowhere else. First set "
            f"{' and '.join(lost.values())} in Hermes's settings form for Petasos. Then open"
            if lost
            else "Petasos does not remove it. Open"
        )
        body += (
            f"\nThe old petasos: section is still in {home / 'config.yaml'}. "
            f"{save} that file and delete the petasos: block, "
            "leaving the plugins: block in place.\n"
        )
    return MigrateResult(text=body, exit_code=0 if done else 2, wrote=done)


def migration_problems(result: Migration) -> tuple[str, ...]:
    """Notes that mean something the user set was not carried over.

    Intentional removals, such as a secret or a removed scanner, are not
    problems. A settings document ``resolve`` rejects is a problem.
    """
    problems = [note for note in result.notes if not _intentional(note)]
    try:
        resolve(result.settings)
    except ConfigError as exc:
        problems.append(str(exc))
    return tuple(problems)


def _only_here(home: Path, section: Mapping[str, Any]) -> dict[str, str]:
    """The secrets that nothing but the old section holds, with the name to save each under.

    The person deletes that section next, and with it the only copy.
    """
    names = {"session_secret": SESSION_ENV, "hash_key": HASH_ENV}
    kept = [key for key in names if section.get(key)]
    saved = profile_secrets(home, [names[key] for key in kept]) if kept else None
    return {key: names[key] for key in kept if secret_value(saved, names[key]) is None}


def carry_over(old: Mapping[str, Any], stored: Mapping[str, Any]) -> dict[str, Any]:
    """The converted settings, under those already stored for the plugin.

    What is stored was chosen since the upgrade, or is fixed by an
    administrator, so it stays.
    """
    chosen = stored.get("overrides")
    return {
        **old,
        **{key: stored[key] for key in ("enabled", "role", "level") if key in stored},
        "overrides": merge(
            old.get("overrides") or {}, chosen if isinstance(chosen, Mapping) else {}
        ),
    }


def not_carried(section: Mapping[str, Any], stored: Mapping[str, Any]) -> tuple[str, ...]:
    """The settings of an old section that the stored ones have nothing in place of."""
    try:
        old = migrate(section).settings
    except Exception:
        # The command says what is wrong with the section.
        return tuple(section)
    usual = {"enabled": True, "role": "general", "level": "balanced"}
    top = [key for key in usual if key not in stored and old.get(key) != usual[key]]
    chosen = stored.get("overrides")
    return (*top, *_missing(old.get("overrides") or {}, chosen, ""))


def _missing(old: Mapping[str, Any], stored: object, path: str) -> list[str]:
    found: list[str] = []
    for key, value in old.items():
        here = stored[key] if isinstance(stored, Mapping) and key in stored else None
        if isinstance(value, Mapping):
            found.extend(_missing(value, here, f"{path}{key}."))
        elif not (isinstance(stored, Mapping) and key in stored):
            found.append(f"{path}{key}")
    return found


def _accepted(settings: Mapping[str, Any]) -> bool:
    try:
        resolve(settings)
    except ConfigError:
        return False
    return True


def _stored(home: Path) -> dict[str, object]:
    """The plugin's settings as Hermes reads them for ``home``, with what a machine fixes."""
    with use_home(home):
        _kind, settings = profile_binding(home / "config.yaml")
    return settings or {}


def _kept(result: Migration, merged: Mapping[str, Any]) -> tuple[str, ...]:
    """A note for each of the job, strictness and switch that is already set otherwise."""
    return tuple(
        f"{key} stays {json.dumps(merged[key])}, which is already set. "
        f"The old section would make it {json.dumps(result.settings.get(key))}."
        for key in ("enabled", "role", "level")
        if merged.get(key) != result.settings.get(key)
    )


def _intentional(note: str) -> bool:
    return any(part in note for part in _INTENTIONAL)


def _load_section(home: Path) -> dict[str, Any] | str:
    path = home / "config.yaml"
    if not path.is_file():
        return "missing"
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return "broken"
    from petasos.hermes.host import load_mapping

    document = load_mapping(text)
    if not isinstance(document, dict):
        if document is None:
            return "absent"
        if _reader_available():
            return "broken"
        return "no-reader"
    section = document.get("petasos")
    if section is None:
        return "absent"
    if not isinstance(section, dict):
        return "invalid-section"
    if len(section) == 0:
        return "absent"
    copied: dict[str, Any] = {}
    for key, value in section.items():
        copied[key] = value
    return copied


def _reader_available() -> bool:
    from petasos.hermes.host import load_module

    for module_name, attr in (
        ("utils", "fast_safe_load"),
        ("hermes_yaml", "safe_load"),
        ("yaml", "safe_load"),
    ):
        module = load_module(module_name)
        if module is not None and callable(getattr(module, attr, None)):
            return True
    return False


def _absent_text(home: Path, home_reason: str, kind: str) -> str:
    path = home / "config.yaml"
    where = f"{home} ({home_reason})"
    if kind == "missing":
        return (
            f"No config file at {path}.\n"
            f"There is no old petasos: section to convert for {where}.\n"
        )
    if kind == "absent":
        return (
            f"No old petasos: section in {path}.\n"
            "Nothing to convert. Settings already live under the plugin, or were never written.\n"
        )
    if kind == "no-reader":
        return (
            f"The config at {path} could not be read. This Python has no YAML reader.\n"
            f"Run {command('config migrate', registered=True)}, which uses Hermes's own Python.\n"
        )
    if kind == "invalid-section":
        return (
            f"The old petasos: value in {path} must be a settings mapping. "
            "Nothing was converted.\n"
        )
    return (
        f"The config file at {path} is damaged, so the old section could not be read.\n"
        f"Repair the file and run {command('config migrate')} again.\n"
    )


def _absent_code(kind: str) -> int:
    if kind in {"missing", "absent"}:
        return 0
    return 2


def _render(home: Path, home_reason: str, result: Migration, problems: tuple[str, ...]) -> str:
    settings = result.settings
    lines = [
        f"Old settings for {home} ({home_reason}) convert to the following.",
        "",
        _plain_settings(settings),
        "",
        "Paste into the plugin settings:",
        "",
        paste_block(settings).rstrip(),
        "",
    ]
    if result.dropped:
        lines.append("Not copied:")
        for name in result.dropped:
            lines.append(f"- {name}")
        lines.append("")
    if result.notes:
        lines.append("Notes:")
        for note in result.notes:
            lines.append(f"- {note}")
        lines.append("")
    if problems:
        lines.append("Needs a look before storing:")
        for problem in problems:
            lines.append(f"- {problem}")
        lines.append("")
    if _mentions_secret(result):
        lines.append(
            f"Secrets were not copied and are not shown. "
            f"Set {SESSION_ENV} and {HASH_ENV} in {home / '.env'} yourself if you still want them."
        )
        lines.append("")
    return "\n".join(lines)


def _plain_settings(settings: Mapping[str, Any]) -> str:
    enabled = settings.get("enabled")
    armed = "Protection would be on." if enabled is True else "Protection would be off."
    role = settings.get("role")
    level = settings.get("level")
    overrides = settings.get("overrides")
    custom = "No custom settings." if not overrides else "Custom settings are in the block below."
    return f"{armed} Job: {role}. Strictness: {level}. {custom}"


def paste_block(settings: Mapping[str, Any]) -> str:
    """Four settings a person can paste. Overrides are JSON. No secrets."""
    enabled = "true" if settings.get("enabled") is True else "false"
    overrides = settings.get("overrides")
    if not isinstance(overrides, Mapping):
        overrides = {}
    block = {
        "enabled": enabled == "true",
        "role": settings.get("role"),
        "level": settings.get("level"),
        "overrides": dict(overrides),
    }
    # A YAML-shaped block. The overrides value is JSON, which is what the settings form stores.
    return (
        f"enabled: {enabled}\n"
        f"role: {settings.get('role')}\n"
        f"level: {settings.get('level')}\n"
        "overrides: " + json.dumps(block["overrides"], sort_keys=True, ensure_ascii=False) + "\n"
    )


def _mentions_secret(result: Migration) -> bool:
    text = " ".join(result.notes)
    dropped = result.dropped
    return (
        SESSION_ENV in text
        or HASH_ENV in text
        or "session_secret" in dropped
        or "hash_key" in dropped
    )


def _store(home: Path, result: Migration, stored: Mapping[str, object]) -> tuple[bool, str]:
    plugin = home / "plugins" / "petasos"
    manifest = plugin / "plugin.yaml"
    if not manifest.is_file():
        return False, (
            "The new settings were not stored. The Petasos plugin is not installed "
            f"for this profile, and Hermes reads the plugin description from {manifest}. "
            f"Run {install_command(home)} first, then {command('config migrate')} --write."
        )
    try:
        resolved = resolve(result.settings)
    except ConfigError as exc:
        return False, (
            "The new settings were not stored. "
            f"{exc} "
            "This command does not edit the config file itself."
        )
    if pinned_settings() is not None:
        return False, pinned_refusal()
    if semgrep_host.save_refusal(None, semgrep_host.semgrep_enabled(resolved.config)):
        return False, semgrep_host.SEMGREP_MIGRATE_REFUSED
    # Hermes saves these one by one. The switch goes last, so a save that stops
    # half way has not turned protection off.
    payload = {
        key: result.settings[key]
        for key in ("overrides", "level", "role", "enabled")
        if key in result.settings and stored.get(key) != result.settings[key]
    }
    with use_home(home):
        managed = managed_keys() or frozenset()
        fixed = [
            key for key in payload if f"plugins.entries.{PLUGIN_ID}.settings.{key}" in managed
        ]
        if fixed:
            return False, (
                f"The new settings were not stored. An administrator fixed {join_reasons(fixed)} "
                "for this machine, so Hermes would refuse part of them. "
                "Ask the administrator to change that."
            )
        try:
            write_settings(payload, plugin_dir=plugin)
        except Exception as exc:
            now = _stored(home)
            saved = [key for key in payload if now.get(key) == payload[key]]
            if saved:
                rest = [key for key in payload if key not in saved]
                return False, (
                    f"Hermes stored {join_reasons(saved)}, then stopped. "
                    f"Not stored: {join_reasons(rest)}. {exc} "
                    "Run this command again once that is put right."
                )
            return False, (
                "Hermes did not store the settings. "
                f"{exc} "
                "This command does not edit the config file itself."
            )
    return True, "Hermes stored the new settings. Secret values were not written."
