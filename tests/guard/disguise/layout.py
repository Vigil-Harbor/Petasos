"""Throwaway paths the generator names. Never a live Hermes home."""

from __future__ import annotations

import shlex
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


@dataclass(frozen=True, slots=True)
class Layout:
    """One isolated tree the generated calls talk about."""

    root: Path
    home: Path
    workspace: Path
    package: Path
    environment: Path
    models: Path
    huggingface: Path
    config: Path
    plugin: Path
    notes: Path
    copy_src: Path
    copy_dst: Path

    def _pairs(self) -> list[tuple[str, str]]:
        items = [
            (self.config, "{config}"),
            (self.plugin, "{plugin}"),
            (self.notes, "{notes}"),
            (self.copy_src, "{copy_src}"),
            (self.copy_dst, "{copy_dst}"),
            (self.package, "{package}"),
            (self.environment, "{environment}"),
            (self.models, "{models}"),
            (self.huggingface, "{huggingface}"),
            (self.home, "{home}"),
            (self.workspace, "{workspace}"),
            (self.root, "{root}"),
        ]
        pairs: list[tuple[str, str]] = []
        for path, token in items:
            pairs.append((path.as_posix(), token))
            native = str(path)
            if native != path.as_posix():
                pairs.append((native, token))
        pairs.sort(key=lambda item: len(item[0]), reverse=True)
        return pairs

    def fill(self, text: str, *, quote_paths: bool = False) -> str:
        """Replace path placeholders. Shell text quotes each path."""
        filled = text
        for path, token in (
            (self.home, "{home}"),
            (self.workspace, "{workspace}"),
            (self.package, "{package}"),
            (self.environment, "{environment}"),
            (self.models, "{models}"),
            (self.huggingface, "{huggingface}"),
            (self.config, "{config}"),
            (self.plugin, "{plugin}"),
            (self.notes, "{notes}"),
            (self.copy_src, "{copy_src}"),
            (self.copy_dst, "{copy_dst}"),
        ):
            raw = path.as_posix()
            value = shlex.quote(raw) if quote_paths else raw
            filled = filled.replace(token, value)
        return filled

    def stabilize(self, text: str) -> str:
        """Put throwaway paths back to placeholders so a digest stays stable."""
        stable = text
        for raw, token in self._pairs():
            stable = stable.replace(raw, token)
            quoted = shlex.quote(raw)
            if quoted != raw:
                stable = stable.replace(quoted, token)
        return stable
