"""Which Hermes profile a report covers, and which others nobody checks.

Hermes loads plugins per profile, so protection in one says nothing about the
next. A person who reads "Protected" must not take it for the whole Hermes.
"""

from __future__ import annotations

import os
from pathlib import Path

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
from petasos.hermes.invocation import command
from petasos.hermes.settings import PLUGIN_ID
from petasos.hermes.target import profile_home


def profile_name(home: Path) -> str:
    """The name Hermes uses for ``home``: a named profile, or ``default``."""
    return home.name if home.parent.name == "profiles" else "default"


def other_profiles_checks(home: Path) -> tuple[Check, ...]:
    """The other profiles of this Hermes that nobody checks, or that were not read.

    A profile left on the plugin from 0.5 looks protected in its own config and
    is not, and doctor cannot tell for one it did not read. Each is a warning,
    so the plain report names it and does not end in an all-clear. A profile
    without Petasos is a choice a person may make, so it is only mentioned.
    """
    base = profile_home(home, "default")
    found = {"default": base}
    for profile in list_hermes_profiles(root=base):
        found[str(profile["name"])] = Path(str(profile["path"])).parent
    found.pop(profile_name(home), None)
    active = read_active_profile(base) or "default"
    checks: list[Check] = []
    bare: dict[str, Path] = {}
    for name, other in found.items():
        starts = f"Hermes starts {name} unless you name another profile." if name == active else ""
        if leads_outside(base, other):
            checks.append(
                Check(
                    id=f"profile_{name}",
                    status="warn",
                    summary=(
                        f"Profile {name} is a link to a folder outside this Hermes home, so this "
                        "report did not read it and cannot say whether anything checks it."
                    ),
                    meaning=f"{starts} Check it by the folder it leads to.".strip(),
                    next_step=command("doctor", home=Path(os.path.realpath(other))),
                )
            )
            continue
        on = _guarded(other)
        # Every profile runs one environment, so an entry from 0.5 is given this package.
        if on is not False and from_0_5(_entry(other)):
            checks.append(
                Check(
                    id=f"profile_{name}",
                    status="warn",
                    summary=(
                        f"Profile {name} still has the plugin from Petasos 0.5, "
                        "so nothing checks tool calls there."
                    ),
                    meaning=(
                        "That plugin does not run with this version of Petasos, and the profiles "
                        f"of one Hermes share one version. Upgrade {name} too. {starts}"
                    ).strip(),
                    next_step=install_command(other),
                )
            )
        elif not on:
            bare[name] = other
    if bare:
        listed = f"{'profile' if len(bare) == 1 else 'profiles'} {join_reasons(list(bare))}"
        starts = f" Hermes starts {active} unless you name another profile."
        checks.append(
            Check(
                id="other_profiles",
                status="info",
                summary=(
                    f"Petasos is not turned on in {listed}, so nothing checks tool calls there."
                    + (starts if active in bare else "")
                ),
                meaning="Each Hermes profile needs its own install.",
                next_step=install_command(bare.get(active) or next(iter(bare.values()))),
            )
        )
    return tuple(checks)


def _entry(home: Path) -> Path:
    return home / "plugins" / PLUGIN_ID / "__init__.py"


def _guarded(home: Path) -> bool | None:
    """Whether Hermes is set to load Petasos for ``home`` and Petasos is not paused.

    None when the config cannot be read.
    """
    if not _entry(home).is_file():
        return False
    document, problem = read_config(home / "config.yaml")
    if problem is not None:
        return None
    try:
        effective = managed_overlay(document if isinstance(document, dict) else {})
    except Exception:
        return None
    on, off = plugin_lists(effective)
    paused = settings_mapping(effective, PLUGIN_ID).get("enabled") is False
    return PLUGIN_ID in on and PLUGIN_ID not in off and not paused
