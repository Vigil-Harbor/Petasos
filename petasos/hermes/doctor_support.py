"""Shared reading and wording helpers for the doctor checks.

Nothing here decides a verdict. The checks call these and keep the sentences.
"""

from __future__ import annotations

import contextlib
import os
import re
from collections.abc import Iterator, Mapping
from typing import TYPE_CHECKING

from petasos.hermes.invocation import command, in_home, released_command
from petasos.hermes.invocation import quote_path as quote_path
from petasos.hermes.manifest import uses_sdk

if TYPE_CHECKING:
    from pathlib import Path

_ENV_PATTERN = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}")


def sentence(text: str) -> str:
    """``text`` as a sentence: a capital letter and a closing stop."""
    if not text:
        return text
    body = text[0].upper() + text[1:]
    if body.endswith((".", "!", "?")):
        return body
    return body + "."


def join_reasons(parts: list[str]) -> str:
    """A list of reasons as one clause."""
    if len(parts) == 1:
        return parts[0]
    if len(parts) == 2:
        return f"{parts[0]} and {parts[1]}"
    return ", ".join(parts[:-1]) + f", and {parts[-1]}"


def install_command(home: Path, *, registered_available: bool = True, force: bool = False) -> str:
    """The command that puts the plugin of ``home`` right.

    It is the README's command, except for someone who works from a checkout or
    has a profile whose plugin a checkout wrote. ``force`` replaces a directory
    that belongs to another plugin.
    """
    sdk = uses_sdk(home / "plugins" / "petasos")
    if sdk or not _from_checkout(home):
        replace = (home / "plugins" / "petasos").exists()
        # The new plugin directory comes without the scanners a person added.
        again = [
            command(f"scanner add {name}", registered=True, home=home) for name in _added(home)
        ]
        return "; ".join([released_command(home, replace=replace, sdk=sdk), *again])
    line = command("hermes install", home=home, registered_available=registered_available)
    return f"{line} --force" if force else line


def _added(home: Path) -> list[str]:
    """The scanners in the plugin's dependency list, by the name ``scanner add`` takes."""
    from petasos.hermes.dependencies import petasos_requirement
    from petasos.scanners.registry import REGISTRY

    requirement = petasos_requirement(home / "plugins" / "petasos" / "pyproject.toml")
    extras = requirement[0] if requirement is not None else ()
    return [spec.id for spec in REGISTRY if spec.extra in extras]


def _from_checkout(home: Path) -> bool:
    from petasos.hermes.dashboard.manifest import DASHBOARD_DIR, tab_source
    from petasos.hermes.home import leads_outside, profile_directories
    from petasos.hermes.target import profile_home
    from petasos.hermes.wheel import wheel_source

    if tab_source() == DASHBOARD_DIR:
        return True
    # Every profile runs the same environment, so one local wheel decides for all.
    base = profile_home(home, "default")
    return any(
        wheel_source(each / "plugins" / "petasos" / "pyproject.toml") is not None
        for each in (base, *profile_directories(base))
        if not leads_outside(base, each)
    )


def enable_command(home: Path) -> str:
    """Hermes's own command that turns the plugin on for ``home``.

    It also installs the wheel beside the plugin files, which a Python
    without Hermes cannot do.
    """
    return in_home(home, "hermes plugins enable petasos")


def enable_advice(home: Path, document: object) -> str:
    """Offer a profile enable only when managed plugin lists permit it."""
    from petasos.hermes.host import managed_document, managed_keys
    from petasos.hermes.pinning import owned_paths

    enabled, disabled = plugin_lists(document)
    keys = managed_keys() or frozenset()
    blocked = {
        key
        for key, prevents_enable in (
            ("plugins.enabled", "petasos" not in enabled),
            ("plugins.disabled", "petasos" in disabled),
        )
        if prevents_enable and key in keys
    }
    if not blocked:
        return enable_command(home)
    try:
        owned = {".".join(path) for path in owned_paths(managed_document() or {})}
    except ValueError:
        owned = set()
    if blocked <= owned:
        return (
            "The plugin selection is fixed at machine level. Review removing the pin: "
            f"{command('hermes unpin', registered=False, home=home)}. "
            "Review the profile changes it lists before adding --accept-profile-changes --write."
        )
    return (
        "Ask the administrator to enable Petasos in the machine-level plugin lists. "
        f"Then check with {command('doctor', home=home)}."
    )


def ask_hermes() -> str:
    """The step for a check that only Hermes's own Python can answer."""
    return command("doctor", registered=True)


def refresh_command(home: Path) -> str:
    """The command that admits a saved development wheel through Hermes."""
    return in_home(home, command("hermes refresh", registered=True, home=False))


def rebuild_command(home: Path) -> str:
    """Hermes's own commands that build the environment of ``home`` again.

    For a Hermes with no Petasos it can load: the plugin's stand-in answers
    ``hermes petasos refresh`` there and can only name the install again.
    Hermes builds nothing for a plugin that is already on, so it goes off first.
    """
    return f"{in_home(home, 'hermes plugins disable petasos')}; {enable_command(home)}"


def migrate_command(home: Path) -> str:
    """The migrate command for ``home``."""
    return command("config migrate", home=home)


def at_path(document: object, path: str) -> object:
    """The value at a dotted path, or None when a step is missing."""
    node = document
    for part in path.split("."):
        if not isinstance(node, Mapping) or part not in node:
            return None
        node = node[part]
    return node


def plugin_settings(document: object, plugin_id: str) -> dict[str, object] | None:
    """The plugin's settings mapping, or None when the document has none."""
    if not isinstance(document, dict):
        return None
    plugins = document.get("plugins")
    if not isinstance(plugins, dict):
        return None
    entries = plugins.get("entries")
    if not isinstance(entries, dict):
        return None
    owned = entries.get(plugin_id)
    if not isinstance(owned, dict):
        return None
    settings = owned.get("settings")
    if not isinstance(settings, dict):
        return None
    return {str(key): value for key, value in settings.items()}


def settings_mapping(document: object, plugin_id: str) -> dict[str, object]:
    """The four effective settings keys, including Hermes's legacy fallback."""
    from petasos.hermes.settings import PLUGIN_ID, effective_plugin_settings

    if plugin_id == PLUGIN_ID:
        return effective_plugin_settings(document)
    settings = plugin_settings(document, plugin_id)
    return {
        key: settings[key]
        for key in ("enabled", "role", "level", "overrides")
        if settings is not None and key in settings
    }


def plugin_lists(document: object) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """``(enabled names, disabled names)`` from a config document."""
    if not isinstance(document, dict):
        return (), ()
    plugins = document.get("plugins")
    if not isinstance(plugins, dict):
        return (), ()
    return _names(plugins.get("enabled")), _names(plugins.get("disabled"))


def _names(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(str(item) for item in value)


def legacy_present(document: object) -> bool:
    """True when a non-empty top-level ``petasos:`` section is still in the file."""
    if not isinstance(document, dict):
        return False
    section = document.get("petasos")
    return isinstance(section, dict) and len(section) > 0


def expansions(settings: Mapping[str, object]) -> tuple[str, ...]:
    """``${NAME}`` sequences Hermes would replace when it reads the file."""
    found: list[str] = []
    _walk_expansions(settings, found)
    return tuple(dict.fromkeys(found))


def _walk_expansions(value: object, found: list[str]) -> None:
    active: set[int] = set()
    visited: set[int] = set()
    pending = [(value, False)]
    while pending:
        node, leaving = pending.pop()
        if isinstance(node, str):
            found.extend(_ENV_PATTERN.findall(node))
            continue
        if not isinstance(node, (Mapping, list)):
            continue
        identity = id(node)
        if leaving:
            active.remove(identity)
            visited.add(identity)
            continue
        if identity in active:
            raise ValueError("The config contains a recursive YAML alias.")
        if identity in visited:
            continue
        active.add(identity)
        pending.append((node, True))
        items = node.values() if isinstance(node, Mapping) else node
        pending.extend((item, False) for item in reversed(list(items)))


def read_config(path: Path) -> tuple[object, str | None]:
    """The config document and a problem code.

    The problem is None when the file is missing or readable, ``broken`` when
    it cannot be parsed, and ``no-reader`` when this Python has no YAML reader.
    """
    if not path.is_file():
        return None, None
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None, "broken"
    from petasos.hermes.host import load_mapping

    document = load_mapping(text)
    if isinstance(document, dict) or document is None:
        try:
            _walk_expansions(document, [])
        except ValueError:
            return None, "broken"
        return document, None
    if reader_available():
        return None, "broken"
    return None, "no-reader"


def reader_available() -> bool:
    """True when this Python can parse a Hermes config file."""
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


def version_ok(found: str, spec: str) -> bool:
    """True when ``found`` meets a minimum final Hermes release.

    Accept two/three release numbers, optional ``v``, numbered ``a``, ``b``,
    ``rc``, ``post`` and ``dev`` suffixes (dot/hyphen separators allowed),
    and a local ``+build`` identifier. Unknown forms never pass. This is a
    final-release minimum check, not a general package specifier parser.
    """
    requirement = spec.strip()
    if not requirement.startswith(">="):
        return False
    have = _version_tuple(found)
    need = _version_tuple(requirement[2:])
    if have is None or need is None:
        return False
    return have >= need


def _version_tuple(text: str) -> tuple[int, int, int, int] | None:
    match = re.fullmatch(
        r"v?([0-9]+)\.([0-9]+)(?:\.([0-9]+))?"
        r"(?P<pre>[-.]?(?:a|b|rc)[-.]?[0-9]+)?"
        r"(?P<post>[-.]?post[-.]?[0-9]+)?"
        r"(?P<dev>[-.]?dev[-.]?[0-9]+)?"
        r"(?:\+[a-z0-9]+(?:[-._][a-z0-9]+)*)?",
        text.strip(),
        re.IGNORECASE,
    )
    if match is None:
        return None
    # Only the position relative to the final release matters for this check.
    stage = -1 if match["pre"] else 1 if match["post"] else -1 if match["dev"] else 0
    return int(match[1]), int(match[2]), int(match[3] or "0"), stage


def paths_summary(paths: tuple[str, ...]) -> str:
    """The one line the default output uses for the protected-path list."""
    count = len(paths)
    if count == 0:
        return "Petasos could not list the places an agent could change to turn protection off."
    if count == 1:
        return "Petasos watches 1 place an agent could change to turn protection off."
    return f"Petasos watches {count} places an agent could change to turn protection off."


@contextlib.contextmanager
def use_home(home: Path) -> Iterator[None]:
    """Point Hermes lookups at ``home`` for one report.

    A context-local override is used when Hermes provides one, so a dashboard
    request does not change the process environment. Without that override the
    ``HERMES_HOME`` variable is set and restored.
    """
    token = _set_override(home)
    previous = os.environ.get("HERMES_HOME")
    changed = False
    if token is None:
        os.environ["HERMES_HOME"] = str(home)
        changed = True
    try:
        yield
    finally:
        if token is not None:
            _reset_override(token)
        if changed:
            if previous is None:
                os.environ.pop("HERMES_HOME", None)
            else:
                os.environ["HERMES_HOME"] = previous


def _set_override(home: Path) -> object | None:
    try:
        import hermes_constants  # type: ignore[import-not-found]
    except Exception:
        return None
    setter = getattr(hermes_constants, "set_hermes_home_override", None)
    if not callable(setter):
        return None
    try:
        token: object = setter(home)
        return token
    except Exception:
        return None


def _reset_override(token: object) -> None:
    try:
        import hermes_constants
    except Exception:
        return
    reset = getattr(hermes_constants, "reset_hermes_home_override", None)
    if not callable(reset):
        return
    try:
        reset(token)
    except Exception:
        return
