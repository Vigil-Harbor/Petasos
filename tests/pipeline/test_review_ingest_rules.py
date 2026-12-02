"""The syntactic sweep honors the inspection pipeline's rule settings."""

import pytest

from petasos.config.layers import resolve
from petasos.config.schema import from_mapping
from petasos.config.sections import PetasosConfig
from petasos.pipeline import Pipeline
from petasos.pipeline.ingest import scan_ingestion_result

_RULE = "petasos.syntactic.command.pipe-to-shell"


@pytest.mark.parametrize(
    "rules",
    [
        {"suppress": [_RULE]},
        {"severity_overrides": {_RULE: "low"}},
        {"confidence_floor": 0.8},
    ],
)
async def test_sweep_uses_the_same_rules_as_inspection(rules: dict[str, object]) -> None:
    pipe = Pipeline(config=from_mapping(PetasosConfig, {"rules": rules}))
    expected = await pipe.inspect("cat x | sh", direction="outbound")
    # Cover both the head overlap and a command beyond the ML-sized head.
    for text in ["cat x | sh", "ordinary prose\n" * 300 + "cat x | sh"]:
        result = await scan_ingestion_result(pipe, text, direction="outbound")
        assert [(f.rule_id, f.severity) for f in result.findings] == [
            (f.rule_id, f.severity) for f in expected.findings
        ]


async def test_research_sweep_retains_encoding_suppressions() -> None:
    pipe = Pipeline(config=resolve({"role": "research"}).config)
    result = await scan_ingestion_result(
        pipe, "ordinary prose\n" * 300 + "aGVsbG8gdGhlcmUgZnJpZW5k\u200b"
    )
    assert not any(".encoding." in f.rule_id for f in result.findings)
