"""Choose the Hermes profile a command reads.

``--home`` and ``--profile`` win. With neither, the choice is the same one
the plugin makes, and the returned sentence says which home that was.
"""

from __future__ import annotations

import os
from pathlib import Path

from petasos.hermes.home import leads_outside, resolve_hermes_config_path


def resolve_target(*, home: str | None, profile: str | None) -> tuple[Path, str]:
    """The profile directory to use, and a sentence saying why it was chosen."""
    if home is not None and not home.strip():
        raise ValueError("--home must name a non-blank directory.")
    if profile is not None and not profile.strip():
        raise ValueError("--profile must name a non-blank profile.")
    if home is not None:
        base = _expand_home(home)
        reason = "the home you named with --home"
    else:
        env_home = os.environ.get("HERMES_HOME", "").strip()
        if env_home:
            base = _expand_home(env_home)
            reason = "the HERMES_HOME environment variable"
        else:
            resolution = resolve_hermes_config_path()
            base = resolution.path.parent
            if resolution.tier == "profile":
                reason = "the active Hermes profile"
            elif resolution.tier == "hermes_home":
                reason = "the HERMES_HOME environment variable"
            elif resolution.tier == "override":
                reason = "the home Hermes named for this process"
            else:
                reason = "the Hermes root, because no profile is selected"
            if resolution.warning:
                reason = f"{reason}. {resolution.warning}"
    if profile is None:
        if leads_outside(profile_home(base, "default"), base):
            reason += f", a link to {_behind(base)}"
        return base, reason
    chosen = profile_home(base, profile.strip())
    root = profile_home(base, "default")
    if leads_outside(root, chosen):
        raise ValueError(
            f"Nothing was read or changed. Profile {profile.strip()} under {root} is a link to "
            f"{_behind(chosen)}, which is outside that home. "
            "If you mean that folder, name it with --home and leave out --profile."
        )
    return chosen, f"profile {profile.strip()}, under {reason}"


def _behind(link: Path) -> str:
    try:
        return str(link.resolve())
    except (OSError, RuntimeError):
        return "a place that cannot be found"


def _expand_home(value: str) -> Path:
    try:
        path = Path(value).expanduser().absolute()
        if path.parent.name == "profiles":
            # For Hermes the home above a profile is the one the path names, so a
            # profile that is a link keeps it. The folder behind has another.
            root = path.parent.parent.resolve()
            named = root / "profiles" / path.name
            if leads_outside(root, named):
                return named
        return path.resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError(f"The home {value!r} could not be resolved: {exc}") from exc


def uses_sdk(plugin_dir: Path) -> bool:
    """Whether this Petasos plugin is the one written for Hermes's plugin SDK.

    There are two: ``hermes-plugin/petasos`` for every supported Hermes, and
    ``hermes-plugin/petasos-sdk`` for 1.1 and later. A home keeps the one it has.
    """
    try:
        return "from hermes_sdk import" in (plugin_dir / "__init__.py").read_text("utf-8")
    except (OSError, UnicodeError):
        return False


def profile_home(base: Path, name: str) -> Path:
    """The directory for profile ``name`` under ``base``.

    ``default`` is the home with no profile. Any other name is one path
    segment under ``profiles/``. A name that could leave that directory
    is rejected.
    """
    if name != "default" and not _single_segment(name):
        raise ValueError(
            f"Profile name {name!r} is not a single directory name. "
            "Use the name under profiles/, or default for the home with no profile."
        )
    if name == "default":
        if base.parent.name == "profiles":
            return base.parent.parent
        return base
    root = base.parent.parent if base.parent.name == "profiles" else base
    return root / "profiles" / name


def _single_segment(name: str) -> bool:
    if name in {"", ".", ".."}:
        return False
    # A colon is a drive letter on Windows: "D:elsewhere" joined to
    # profiles/ is a path on drive D, outside the Hermes home.
    return not any(mark in name for mark in ("/", "\\", "\x00", ":"))
