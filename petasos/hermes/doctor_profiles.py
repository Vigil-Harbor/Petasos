"""Which Hermes profile a report covers, and which others nobody checks.

Hermes loads plugins per profile, so protection in one says nothing about the
next. A person who reads "Protected" must not take it for the whole Hermes.
"""

from __future__ import annotations

from pathlib import Path

from petasos.hermes.doctor_model import Check
from petasos.hermes.doctor_support import (
    install_command,
    join_reasons,
    plugin_lists,
    read_config,
    settings_mapping,
)
from petasos.hermes.home import list_hermes_profiles, read_active_profile
from petasos.hermes.host import managed_overlay
from petasos.hermes.settings import PLUGIN_ID
from petasos.hermes.target import profile_home


def profile_name(home: Path) -> str:
    """The name Hermes uses for ``home``: a named profile, or ``default``."""
    return home.name if home.parent.name == "profiles" else "default"


def other_profiles_check(home: Path) -> Check | None:
    """The other profiles of this Hermes that run without Petasos, or None.

    It does not change the verdict, which is about one profile, and a person
    may leave a profile unguarded on purpose. The text always shows it.
    """
    base = profile_home(home, "default")
    found = {"default": base}
    for profile in list_hermes_profiles(root=base):
        found[str(profile["name"])] = Path(str(profile["path"])).parent
    found.pop(profile_name(home), None)
    bare = {name: other for name, other in found.items() if not _guarded(other)}
    if not bare:
        return None
    names = join_reasons(list(bare))
    active = read_active_profile(base) or "default"
    starts = f" Hermes starts {active} unless you name another profile." if active in bare else ""
    return Check(
        id="other_profiles",
        status="info",
        summary=(
            f"Petasos is not turned on in {'profile' if len(bare) == 1 else 'profiles'} {names}, "
            f"so nothing checks tool calls there.{starts}"
        ),
        meaning="Each Hermes profile needs its own install.",
        next_step=install_command(bare.get(active) or next(iter(bare.values()))),
    )


def _guarded(home: Path) -> bool:
    """True when Hermes is set to load Petasos for ``home`` and Petasos is not paused."""
    if not (home / "plugins" / PLUGIN_ID / "__init__.py").is_file():
        return False
    document, problem = read_config(home / "config.yaml")
    if problem is not None:
        return False
    try:
        effective = managed_overlay(document if isinstance(document, dict) else {})
    except Exception:
        return False
    on, off = plugin_lists(effective)
    paused = settings_mapping(effective, PLUGIN_ID).get("enabled") is False
    return PLUGIN_ID in on and PLUGIN_ID not in off and not paused
