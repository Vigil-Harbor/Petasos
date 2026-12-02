"""Session token protection requires a non-empty signing key."""

import pytest

from petasos.config.secrets import Secrets


def test_empty_session_secret_is_refused_at_construction() -> None:
    with pytest.raises(ValueError, match="session_secret.*non-empty"):
        Secrets(session_secret=b"")

    assert Secrets().session_secret is None
    assert Secrets(session_secret=b"key").session_secret == b"key"
