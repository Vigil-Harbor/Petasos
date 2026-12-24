"""Hermes hands Petasos the secrets it names, and no provider keys."""

from __future__ import annotations

import textwrap
from typing import TYPE_CHECKING

from tests.hermes_host.client import fresh_home
from tests.hermes_host.marks import requires_hermes_sandbox
from tests.hermes_host.test_environment import _process

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

pytestmark = requires_hermes_sandbox

_READ = textwrap.dedent(
    """\
    import json, os
    from pathlib import Path
    import hermes_cli.main
    from agent import secret_scope
    from petasos.hermes.host import profile_secrets
    bulk = []
    build = secret_scope.build_profile_secret_scope
    def counted(home, **options):
        bulk.append(Path(home).name)
        return build(home, **options)
    secret_scope.build_profile_secret_scope = counted
    names = ("PETASOS_SESSION_SECRET", "PETASOS_HASH_KEY")
    home = Path(os.environ["HERMES_HOME"])
    own = profile_secrets(home, names)
    after_own = list(bulk)
    other = profile_secrets(home / "profiles" / "other", names)
    print(json.dumps({"own": own, "after_own": after_own, "other": other, "bulk": bulk}))
    """
)


def test_petasos_asks_for_its_own_profiles_secrets_by_name(
    petasos_wheel: Path, request: pytest.FixtureRequest
) -> None:
    home = fresh_home(petasos_wheel, request.node.name)
    other = home / "profiles" / "other"
    other.mkdir(parents=True)
    for where, value in ((home, "own"), (other, "other")):
        text = f"PETASOS_HASH_KEY={value}\nOPENROUTER_API_KEY=placeholder\n"
        (where / ".env").write_text(text, encoding="utf-8")
    read = _process(petasos_wheel, home, _READ)
    assert read["own"] == {"PETASOS_HASH_KEY": "own"}
    assert read["after_own"] == []
    # Hermes has no read by name for a profile it is not serving.
    assert read["other"] == {"PETASOS_HASH_KEY": "other"}
    assert read["bulk"] == ["other"]
