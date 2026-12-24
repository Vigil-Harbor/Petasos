"""Throwaway paths the generator names. Never a live Hermes home."""

from __future__ import annotations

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

    def fill(self, text: str) -> str:
        """Replace path placeholders with this tree's posix paths."""
        mapping = {
            "{home}": self.home.as_posix(),
            "{workspace}": self.workspace.as_posix(),
            "{package}": self.package.as_posix(),
            "{environment}": self.environment.as_posix(),
            "{models}": self.models.as_posix(),
            "{huggingface}": self.huggingface.as_posix(),
            "{config}": self.config.as_posix(),
            "{plugin}": self.plugin.as_posix(),
            "{notes}": self.notes.as_posix(),
            "{copy_src}": self.copy_src.as_posix(),
            "{copy_dst}": self.copy_dst.as_posix(),
        }
        filled = text
        for key, value in mapping.items():
            filled = filled.replace(key, value)
        return filled
