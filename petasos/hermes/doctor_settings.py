"""Doctor checks for settings, secrets, and which values are really custom."""

from __future__ import annotations

import base64
import json
from typing import TYPE_CHECKING

from petasos.config.layers import LEVELS, ROLES, Resolved, resolve
from petasos.config.schema import ConfigError, leaves, to_mapping
from petasos.config.sections import PetasosConfig
from petasos.hermes.doctor_model import Check, Status
from petasos.hermes.doctor_support import (
    ask_hermes,
    at_path,
    expansions,
    join_reasons,
    legacy_present,
    migrate_command,
    sentence,
    settings_mapping,
)
from petasos.hermes.host import profile_secrets
from petasos.hermes.invocation import command
from petasos.hermes.migrate_cmd import not_carried
from petasos.hermes.settings import (
    HASH_ENV,
    PLUGIN_ID,
    SESSION_ENV,
    pinned_settings,
    secret_value,
)

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

_LEVEL_PLAIN = {
    "relaxed": "fewer interruptions and less protection",
    "balanced": "the usual protection",
    "strict": "stricter checks and earlier blocking",
}
_LEVEL_DETAIL = {
    "relaxed": (
        "Checks are looser than usual. If an extra check breaks, "
        "that text is blocked and Petasos keeps going."
    ),
    "balanced": (
        "Checks are at the usual strictness. If an extra check breaks, "
        "that text is blocked and Petasos keeps going."
    ),
    "strict": (
        "Checks are strict. If an extra check breaks, the text is blocked and "
        "Petasos stops. Personal information a check reports is hidden."
    ),
}
_FAIL_PLAIN = {
    "open": "if an extra check breaks, the text is let through",
    "degraded": "if an extra check breaks, that text is blocked and Petasos keeps going",
    "closed": "if an extra check breaks, the text is blocked and Petasos stops",
}
_POSTURE_PLAIN = {
    "block": "dangerous tool calls are blocked",
    "approve": "dangerous tool calls wait for a person to confirm them",
}


def settings_check(
    document: object,
    read_problem: str | None,
    home: Path,
) -> tuple[Resolved | None, Check, bool, dict[str, object]]:
    """The settings check, whether an old section remains, and facts for status.

    The facts are ``readable``, ``role``, ``level``, ``petasos_enabled``, and
    ``settings_error``. An override that does not change the role and level
    is left out of the summary.
    """
    raw = settings_mapping(document, PLUGIN_ID)
    stored_role = raw.get("role")
    stored_level = raw.get("level")
    stored_enabled = raw.get("enabled", True)
    facts: dict[str, object] = {
        "readable": read_problem is None,
        "role": stored_role if isinstance(stored_role, str) else None,
        "level": stored_level if isinstance(stored_level, str) else None,
        "petasos_enabled": stored_enabled is True if read_problem is None else None,
        "settings_error": None,
    }
    if read_problem == "no-reader":
        facts["settings_error"] = {
            "path": "",
            "message": "The settings file could not be read.",
        }
        return (
            None,
            Check(
                id="settings",
                status="fail",
                summary="The config file could not be read.",
                meaning=(
                    "This Python cannot read Hermes's config file. "
                    "Hermes's own Python can. Settings were not checked."
                ),
                next_step=ask_hermes(),
            ),
            False,
            facts,
        )
    if read_problem == "broken":
        facts["settings_error"] = {
            "path": "",
            "message": "The settings file could not be read.",
        }
        return (
            None,
            Check(
                id="settings",
                status="fail",
                summary="The config file is damaged, so the settings could not be read.",
                meaning="Petasos cannot trust a config file it cannot read.",
                next_step=f"Repair {home / 'config.yaml'} and run {command('doctor')} again.",
            ),
            False,
            facts,
        )
    legacy = legacy_present(document)
    found = expansions(raw)
    try:
        resolved = resolve(raw)
    except ConfigError as exc:
        path, message = exc.errors[0]
        facts["settings_error"] = {"path": path, "message": message}
        meaning = str(exc)
        if meaning[:1].islower():
            meaning = meaning[0].upper() + meaning[1:]
        steps = [
            "Set role to general, coding, research, support, or admin, "
            "and level to relaxed, balanced, or strict."
        ]
        if legacy:
            meaning = "An old petasos: section is in the config and is not used. " + meaning
            steps.insert(0, migrate_command(home))
        if found:
            listed = ", ".join(found)
            meaning += (
                f" A setting contains {listed}. Hermes replaces that with an "
                "environment value when it reads the file. Write the value itself."
            )
            steps.append("Replace the ${...} text with the value you actually want.")
        return (
            None,
            Check(
                id="settings",
                status="warn",
                summary=(
                    "The settings were rejected. A running Petasos keeps the last settings "
                    "it accepted. A new start stays armed with built-in defaults; the stored "
                    "settings, including enabled, do not apply until they are fixed."
                ),
                meaning=meaning,
                next_step=" Then ".join(steps),
            ),
            legacy,
            facts,
        )
    facts["role"] = resolved.settings.role
    facts["level"] = resolved.settings.level
    facts["petasos_enabled"] = resolved.settings.enabled
    lines: list[str] = []
    detail: list[str] = []
    actions: list[str] = []
    status: Status = "ok"
    if resolved.settings.enabled:
        role = ROLES[resolved.settings.role]
        level = _LEVEL_DETAIL.get(
            resolved.settings.level,
            LEVELS[resolved.settings.level].description,
        )
        purpose = role.description.partition(".")[0]
        lines.append(f"{purpose}, with {_LEVEL_PLAIN[resolved.settings.level]}.")
        detail.extend((role.description, level, *extra_lines(resolved)))
    if not raw and not legacy:
        lines.append(
            "No Petasos settings are stored, so a new start uses the usual settings. "
            "If they were removed while Hermes was running, Petasos keeps the last "
            "settings it accepted until Hermes restarts."
        )
    if not resolved.settings.enabled:
        status = "fail"
        lines.append("Tool calls are not checked until protection is turned on.")
        actions.append(
            "Turn protection on in Hermes's plugin settings. The switch is called enabled."
        )
    if found:
        if status != "fail":
            status = "warn"
        listed = ", ".join(found)
        lines.append(
            f"A setting contains {listed}. Hermes replaces that with an environment "
            "value when it reads the file. Petasos settings should be plain text."
        )
        actions.append("Replace the ${...} text with the value you actually want.")
    return (
        resolved,
        Check(
            id="settings",
            status=status,
            summary=settings_summary(resolved),
            meaning="\n".join(lines),
            next_step=" Then ".join(actions),
            detail=tuple(detail),
        ),
        legacy,
        facts,
    )


def old_secrets_check(document: object, state: Mapping[str, str]) -> Check | None:
    """The secrets a person would lose by deleting the old section, or None.

    ``state`` is what ``secret_checks`` found. The value is never shown.
    """
    section = document.get("petasos") if isinstance(document, dict) else None
    if not isinstance(section, dict):
        return None
    names = {
        "session_secret": ("session secret", SESSION_ENV),
        "hash_key": ("hash key", HASH_ENV),
    }
    lost = [names[key] for key in names if section.get(key) and state[key] != "set"]
    if not lost:
        return None
    what = " and the ".join(name for name, _env in lost)
    asked = (
        "Hermes could not be asked whether it has a copy."
        if "unknown" in state.values()
        else "Hermes has no copy, so this can be the only one."
    )
    return Check(
        id="old_secrets",
        status="warn",
        summary=f"Do not delete the old petasos: section yet. It holds the {what}.",
        meaning=(
            f"{asked} Values are not shown. If you do not need it any more, delete the section."
        ),
        next_step=(
            f"Set {' and '.join(env for _name, env in lost)} in Hermes's settings form for "
            "Petasos before you delete the section."
        ),
    )


def old_settings_check(
    document: object, home: Path, *, holds_secret: bool = False
) -> Check | None:
    """The 0.5 settings nobody converted. None when there are none left to convert.

    One is left while the settings under the plugin hold nothing in its place.
    Once they do, the conversion ran or the person has chosen since, and the
    old section is only clutter. With ``holds_secret`` this does not offer to
    delete the section.
    """
    if not legacy_present(document) or pinned_settings() is not None:
        return None
    or_delete = "" if holds_secret else " If you do not want the old ones, delete that section."
    stored = settings_mapping(document, PLUGIN_ID)
    left = not_carried(document["petasos"], stored) if isinstance(document, dict) else ()
    if stored and left:
        return Check(
            id="old_settings",
            status="warn",
            summary="Some of your settings from Petasos 0.5 are not in use.",
            meaning=(
                f"The old petasos: section of the config still holds {join_reasons(list(left))}, "
                "and the new settings have nothing in its place. The command below shows the "
                "result of adding them, and stores that when you add --write. What you have "
                f"chosen since is kept.{or_delete}"
            ),
            next_step=migrate_command(home),
        )
    if stored:
        return None
    return Check(
        id="old_settings",
        status="warn",
        summary="Your settings from Petasos 0.5 are not in use.",
        meaning=(
            "They are in the old petasos: section of the config. Petasos does not read it, "
            "and uses its usual settings instead. The command below shows what they become, "
            "and stores that when you add --write."
        ),
        next_step=migrate_command(home),
    )


def secret_checks(home: Path, resolved: Resolved | None) -> tuple[Check, Check, dict[str, str]]:
    """The session secret and the hash key, read through Hermes. Values are never included."""
    found = profile_secrets(home, (SESSION_ENV, HASH_ENV))
    if found is None:
        checks = tuple(
            Check(
                id=key,
                status="warn",
                summary=f"The {name} was not checked, because Hermes could not be asked for it.",
                meaning="Petasos reads its secrets only through Hermes. Values are not shown.",
                next_step=ask_hermes(),
            )
            for key, name in (("session_secret", "session secret"), ("hash_key", "hash key"))
        )
        return checks[0], checks[1], {"session_secret": "unknown", "hash_key": "unknown"}
    session_raw = secret_value(found, SESSION_ENV)
    hash_raw = secret_value(found, HASH_ENV)
    session = _session_check(session_raw)
    needed = resolved is not None and resolved.config.anonymization.mode == "hash"
    if hash_raw:
        hashed = Check(
            id="hash_key",
            status="ok",
            summary="The hash key is set. Its value is not shown.",
        )
    elif needed:
        hashed = Check(
            id="hash_key",
            status="warn",
            summary="Hashed hiding of personal information is on, and the hash key is not set.",
            meaning=(
                f"Set the hash key ({HASH_ENV}) in Hermes's settings form for Petasos. "
                "The value is not stored in the config file."
            ),
            next_step=(
                f"Set {HASH_ENV} in Hermes's settings form for Petasos "
                f"and run {command('doctor')} again."
            ),
        )
    else:
        hashed = Check(
            id="hash_key",
            status="ok",
            summary="The hash key is not set. Nothing you have turned on asks for it.",
        )
    state = {
        "session_secret": "unset" if session_raw is None else "set",
        "hash_key": "unset" if not hash_raw else "set",
    }
    return session, hashed, state


def settings_summary(resolved: Resolved) -> str:
    """The one-line settings summary."""
    if not resolved.settings.enabled:
        return "Protection is off."
    return f"Job: {resolved.settings.role}. Strictness: {resolved.settings.level}."


def extra_lines(resolved: Resolved) -> tuple[str, ...]:
    """Lines for values the role or level changed, and for real customisations.

    An override whose value equals what the role and level already produce is
    not a customisation. It is left out.
    """
    current = to_mapping(resolved.config)
    stock = to_mapping(PetasosConfig())
    layered = to_mapping(
        resolve(
            {
                "enabled": resolved.settings.enabled,
                "role": resolved.settings.role,
                "level": resolved.settings.level,
                "overrides": {},
            }
        ).config
    )
    help_text = {info.path: info.help for info in leaves(PetasosConfig)}
    lines: list[str] = []
    for path, source in resolved.origin.items():
        value = at_path(current, path)
        usual = at_path(stock, path)
        from_layers = at_path(layered, path)
        if value == from_layers and (source == "override" or value == usual):
            continue
        lines.append(_leaf_line(path, value, source, help_text.get(path, path), resolved))
    return tuple(lines)


def _leaf_line(
    path: str,
    value: object,
    source: str,
    help_text: str,
    resolved: Resolved,
) -> str:
    where = _where(source, resolved)
    if path == "tools.dangerous_posture" and isinstance(value, str):
        plain = _POSTURE_PLAIN.get(value, value)
        return f"{sentence(plain)} This comes from {where}."
    if path == "fail_mode" and isinstance(value, str):
        return f"{sentence(_FAIL_PLAIN.get(value, value))} This comes from {where}."
    if path == "rules.suppress" and isinstance(value, list):
        # One entry can quiet several checks, so there is no count to give.
        return f"{'Some' if value else 'No'} built-in checks are quieted. This comes from {where}."
    shown = json.dumps(value, ensure_ascii=False, default=str)
    lead = sentence(help_text) if help_text[:1].islower() else help_text
    return f"{lead} It is {shown}. This comes from {where}."


def _where(source: str, resolved: Resolved) -> str:
    if source == "role":
        return f"the {resolved.settings.role} job"
    if source == "level":
        return f"the {resolved.settings.level} strictness"
    if source == "override":
        return "a custom setting"
    return "the usual setting"


def _session_check(raw: str | None) -> Check:
    if raw is None:
        return Check(
            id="session_secret",
            status="ok",
            summary=(
                "The session secret is not set. Session tokens are not tied to this profile."
            ),
        )
    try:
        base64.b64decode(raw, validate=True)
    except Exception:
        return Check(
            id="session_secret",
            status="warn",
            summary="The session secret is set, but Petasos cannot read it.",
            meaning=f"{SESSION_ENV} has to be base64. The value is not shown.",
            next_step=(
                f"Replace {SESSION_ENV} in Hermes's settings form for Petasos with a base64 value."
            ),
        )
    return Check(
        id="session_secret",
        status="ok",
        summary="The session secret is set. Its value is not shown.",
    )
