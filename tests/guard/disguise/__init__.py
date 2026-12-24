"""Generate disguised guardrail changes and hand the text to the guard.

Nothing in this package executes a generated command. The runner builds a
tool call and asks ``Enforcer.tool_call`` to read it.
"""

from __future__ import annotations
