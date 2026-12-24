"""Which Hermes profile a report covers, and which others nobody checks.

Hermes loads plugins per profile, so protection in one says nothing about the
next. A person who reads "Protected" must not take it for the whole Hermes.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from petasos.hermes.doctor_install import from_0_5
from petasos.hermes.doctor_model import Check
from petasos.hermes.doctor_support import (
    install_command,
    join_reasons,
    plugin_lists,
    read_config,
    settings_mapping,
)
from petasos.hermes.home import leads_outside, list_hermes_profiles, read_active_profile
from petasos.hermes.host import managed_overlay
from petasos.hermes.settings import PLUGIN_ID
from petasos.hermes.target import profile_home

if TYPE_CHECKING:
    from collections.abc import Iterable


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
    linked = [name for name, other in found.items() if leads_outside(base, other)]
    # Every profile runs one environment, so an entry from 0.5 is given this package.
    old: dict[str, Path] = {}
    bare: dict[str, Path] = {}
    for name, other in found.items():
        if name in linked:
            continue
        if from_0_5(_entry(other)):
            old[name] = other
        elif not _guarded(other):
            bare[name] = other
    said = []
    if old:
        said.append(
            f"{_profiles(old)} still {'has' if len(old) == 1 else 'have'} the plugin from "
            "Petasos 0.5, which does not run with this version, so nothing checks tool calls "
            "there until it is upgraded too."
        )
    if bare:
        said.append(
            f"Petasos is not turned on in {_profiles(bare).lower()}, "
            "so nothing checks tool calls there."
        )
    if linked:
        said.append(
            f"{_profiles(linked)} {'is a link' if len(linked) == 1 else 'are links'} to a folder "
            "outside this Hermes home, so this report did not read it."
        )
    if not said:
        return None
    unchecked = old | bare
    active = read_active_profile(base) or "default"
    if active in unchecked:
        said.append(f"Hermes starts {active} unless you name another profile.")
    fix = unchecked.get(active) or next(iter(unchecked.values()), None)
    return Check(
        id="other_profiles",
        status="info",
        summary=" ".join(said),
        meaning="Each Hermes profile needs its own install.",
        next_step="" if fix is None else install_command(fix),
    )


def _profiles(names: Iterable[str]) -> str:
    listed = list(names)
    return f"{'Profile' if len(listed) == 1 else 'Profiles'} {join_reasons(listed)}"


def _entry(home: Path) -> Path:
    return home / "plugins" / PLUGIN_ID / "__init__.py"


def _guarded(home: Path) -> bool:
    """True when Hermes is set to load Petasos for ``home`` and Petasos is not paused."""
    if not _entry(home).is_file():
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
