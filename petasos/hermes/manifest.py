"""Generate the Hermes plugin manifest from the settings the library owns.

Choices come from the role and level tables. Help text comes from
``SETTING_HELP`` and the secret help constants, which is the same source
the docs read. Schema defaults are what the form displays. The running
defaults live in ``petasos.config.layers``.
"""

from __future__ import annotations

import json
from pathlib import Path

import petasos
from petasos.config.layers import LEVEL_NAMES, ROLE_NAMES, SETTING_HELP
from petasos.config.secrets import HASH_KEY_HELP, SESSION_SECRET_HELP
from petasos.hermes.plugin import HOOKS
from petasos.hermes.settings import HASH_ENV, PLUGIN_ID, SESSION_ENV
from petasos.scanners.credentials import HF_TOKEN_ENV, HF_TOKEN_HELP

DESCRIPTION = "Content security for Hermes agent tool calls and tool results."
MIN_HERMES = ">=0.23.1"
SDK_MIN_HERMES = ">=1.1.0"

_PLUGIN_DIR = Path(__file__).resolve().parents[2] / "hermes-plugin" / "petasos"
MANIFEST_PATH = _PLUGIN_DIR / "plugin.yaml"
PROJECT_PATH = _PLUGIN_DIR / "pyproject.toml"
ENTRY_PATH = _PLUGIN_DIR / "__init__.py"
_PACKAGED_ENTRY = Path(__file__).resolve().parent / "plugin_entry.txt"
_PROJECT_NAME = "petasos-hermes-plugin"
_PROJECT_DESCRIPTION = "Hermes directory plugin for Petasos. Behaviour lives in the petasos wheel."


def entry_source() -> Path | None:
    """The plugin's own ``__init__.py``, or None when this copy has none.

    Both installs use this one file, because it is what blocks tool calls when
    the package is missing. A checkout has it in the plugin directory. An
    installed wheel carries a copy.
    """
    return next((path for path in (ENTRY_PATH, _PACKAGED_ENTRY) if path.is_file()), None)


def uses_sdk(plugin_dir: Path) -> bool:
    """Whether the installed entry declares the public Hermes SDK plugin."""
    try:
        return "from hermes_sdk import " in (plugin_dir / "__init__.py").read_text(
            encoding="utf-8"
        )
    except (OSError, UnicodeError):
        return False


def release_version() -> str:
    """The package version both generated plugin files ship."""
    return petasos.__version__


def plugin_requirement() -> str:
    """The package the published plugin asks for: this version or a later one.

    The full version, because Hermes keeps an installed package that still
    fits, and reinstalling the plugin must bring its own release with it. No
    upper limit, because every profile shares one environment: with one, two
    profiles would each hold the other to its release and neither could move.
    A later package that cannot run this plugin is reported by the plugin's
    own ``__init__.py``.
    """
    return f"petasos>={release_version()}"


def _quote(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _choices(names: tuple[str, ...]) -> list[str]:
    return [f"      - {name}" for name in names]


def render_manifest(*, sdk: bool = False) -> str:
    """The ``plugin.yaml`` text ``register`` and the schema agree on."""
    lines = [
        f"name: {PLUGIN_ID}",
        f"version: {_quote(release_version())}",
        f"description: {_quote(DESCRIPTION)}",
        f"requires_hermes: {_quote(SDK_MIN_HERMES if sdk else MIN_HERMES)}",
        "provides_hooks:",
    ]
    lines.extend(f"  - {hook}" for hook in (sorted(HOOKS) if sdk else HOOKS))
    lines.extend(
        [
            "config_schema:",
            "  enabled:",
            "    type: bool",
            f"    description: {_quote(SETTING_HELP['enabled'])}",
            "    default: true",
            "  role:",
            "    type: string",
            f"    description: {_quote(SETTING_HELP['role'])}",
            "    choices:",
            *_choices(ROLE_NAMES),
            "    default: general",
            "  level:",
            "    type: string",
            f"    description: {_quote(SETTING_HELP['level'])}",
            "    choices:",
            *_choices(LEVEL_NAMES),
            "    default: balanced",
            "  overrides:",
            "    type: dict",
            f"    description: {_quote(SETTING_HELP['overrides'])}",
            "    default: {}",
            "  session_secret:",
            "    type: secret",
            f"    env: {SESSION_ENV}",
            f"    description: {_quote(SESSION_SECRET_HELP)}",
            "  hash_key:",
            "    type: secret",
            f"    env: {HASH_ENV}",
            f"    description: {_quote(HASH_KEY_HELP)}",
            "  hf_token:",
            "    type: secret",
            f"    env: {HF_TOKEN_ENV}",
            f"    description: {_quote(HF_TOKEN_HELP)}",
            "",
        ]
    )
    return "\n".join(lines)


def render_plugin_project() -> str:
    """The directory ``pyproject.toml``. Version and the wheel range share one source."""
    requirement = plugin_requirement()
    lines = [
        "[project]",
        f"name = {_quote(_PROJECT_NAME)}",
        f"version = {_quote(release_version())}",
        f"description = {_quote(_PROJECT_DESCRIPTION)}",
        'requires-python = ">=3.11"',
        f"dependencies = [{_quote(requirement)}]",
        "",
    ]
    return "\n".join(lines)


def write_manifest(path: Path | None = None) -> Path:
    """Write the manifest and return the path."""
    target = MANIFEST_PATH if path is None else path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_manifest(), encoding="utf-8")
    return target


def write_plugin_project(path: Path | None = None) -> Path:
    """Write the directory ``pyproject.toml`` and return the path."""
    target = PROJECT_PATH if path is None else path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_plugin_project(), encoding="utf-8")
    return target
