"""Where scanner setup and loading get the Hugging Face token.

The default reader takes ``HF_TOKEN``, then ``HUGGING_FACE_HUB_TOKEN``, from
the environment. A host installs its own reader with
:func:`install_token_reader`. No reader opens a saved-token file.
"""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from collections.abc import Callable

_logger = logging.getLogger(__name__)

HF_TOKEN_ENV = "HF_TOKEN"
HUB_TOKEN_ENV = "HUGGING_FACE_HUB_TOKEN"
HF_TOKEN_HELP = (
    "Optional. The same HF_TOKEN as Hermes's Hugging Face provider, so setting or "
    "clearing it here changes that provider key too. Petasos uses it only to "
    "download PromptGuard's gated model."
)


def env_token() -> str | None:
    """The token from the environment, or ``None``."""
    for name in (HF_TOKEN_ENV, HUB_TOKEN_ENV):
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return None


_reader: Callable[[], str | None] = env_token


def install_token_reader(reader: Callable[[], str | None] | None) -> None:
    """Read the token with ``reader`` from now on. ``None`` restores the default."""
    global _reader
    _reader = env_token if reader is None else reader


def hf_token() -> str | None:
    """The token, or ``None``. A reader that raises counts as no token."""
    try:
        value = _reader()
    except Exception as exc:
        _logger.debug("Hugging Face token read failed (%s)", type(exc).__name__)
        return None
    if not isinstance(value, str):
        return None
    return value.strip() or None


def token_name() -> str:
    """The variable :func:`hf_token` reads, for messages about the token.

    ``HUB_TOKEN_ENV`` only when the default reader falls through to it; a host
    reader, such as Hermes's, reads ``HF_TOKEN``.
    """
    fell_through = (
        not os.environ.get(HF_TOKEN_ENV, "").strip() and os.environ.get(HUB_TOKEN_ENV, "").strip()
    )
    return HUB_TOKEN_ENV if _reader is env_token and fell_through else HF_TOKEN_ENV


def shown_host(endpoint: str) -> str:
    """The host of ``HF_ENDPOINT``, for a message.

    Never the whole address: a mirror's can hold a user name, a password or a
    key. Escaped, because it comes from the environment and goes to a terminal.
    """
    try:
        parts = urlsplit(endpoint)
    except ValueError:
        return "another server"
    # An "@" after the host is a password with a "/", "?" or "#" in it, and what
    # looks like the host is then part of the user name or password.
    if not parts.hostname or "@" in parts.path + parts.query + parts.fragment:
        return "another server"
    return ascii(parts.hostname)[1:-1]


__all__ = [
    "HF_TOKEN_ENV",
    "HF_TOKEN_HELP",
    "HUB_TOKEN_ENV",
    "env_token",
    "hf_token",
    "install_token_reader",
    "shown_host",
    "token_name",
]
