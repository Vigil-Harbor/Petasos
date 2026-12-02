"""Invalid legacy arm switches cannot produce a paste block that turns protection off."""

from pathlib import Path

import pytest
import yaml

from petasos.hermes.migrate_cmd import migrate_profile


@pytest.mark.parametrize("enabled", ['"true"', '"false"', "0", "1", "null"])
def test_invalid_arm_switch_is_reported_and_paste_block_stays_enabled(
    tmp_path: Path, enabled: str
) -> None:
    (tmp_path / "config.yaml").write_text(f"petasos:\n  enabled: {enabled}\n", encoding="utf-8")

    result = migrate_profile(tmp_path, home_reason="test", write=True, proceed=False)

    assert result.exit_code == 2
    assert not result.wrote
    assert "enabled" in result.text.split("Needs a look before storing:")[1]
    block = result.text.split("Paste into the plugin settings:\n\n")[1].split("\n\n")[0]
    assert yaml.safe_load(block)["enabled"] is True
