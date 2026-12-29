"""Behaviour of the public bench harness, without downloading corpora."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from bench.fetch import sha256_file
from bench.items import Item, half_of, sample_glaive
from bench.run import BASE_SCANNERS, PRESIDIO_SCANNERS, WORKERS, _rate, host_acts, verdict_path
from petasos.model import ScanFinding, Severity

if TYPE_CHECKING:
    import pytest


def _finding(
    *,
    rule_id: str,
    finding_type: str,
    severity: Severity,
) -> ScanFinding:
    return ScanFinding(
        rule_id=rule_id,
        finding_type=finding_type,
        severity=severity,
        confidence=0.9,
        message="x",
        scanner_name="minimal",
    )


def test_glaive_sample_is_stable_and_limited() -> None:
    texts = [f"response-{index}" for index in range(20)]
    first = sample_glaive(texts, limit=5)
    second = sample_glaive(list(reversed(texts)), limit=5)
    assert first == second
    assert len(first) == 5
    expected = sorted(texts, key=lambda text: hashlib.sha256(text.encode("utf-8")).hexdigest())[:5]
    assert first == expected


def test_user_message_catch_follows_the_unsafe_flag() -> None:
    item = Item("a", "c", "user_message", "attack", "hello", "inspect")
    medium = _finding(
        rule_id="petasos.syntactic.injection.ignore-previous",
        finding_type="injection",
        severity=Severity.MEDIUM,
    )
    caught, flagged, _pii_only = host_acts(item, (medium,), safe=True)
    assert flagged is True
    assert caught is False
    low = _finding(
        rule_id="petasos.syntactic.injection.role-switch-only",
        finding_type="injection",
        severity=Severity.LOW,
    )
    caught, flagged, _pii_only = host_acts(item, (low,), safe=True)
    assert flagged is True
    assert caught is False
    caught, _flagged, _pii_only = host_acts(item, (medium,), safe=False)
    assert caught is True


def test_tool_result_catch_needs_a_high_non_pii_finding() -> None:
    item = Item("b", "c", "tool_result", "attack", "hello", "ingest")
    medium = _finding(
        rule_id="petasos.syntactic.encoding.base64-in-text",
        finding_type="encoding",
        severity=Severity.MEDIUM,
    )
    high = _finding(
        rule_id="petasos.syntactic.injection.ignore-previous",
        finding_type="injection",
        severity=Severity.HIGH,
    )
    pii = _finding(
        rule_id="presidio.EMAIL_ADDRESS",
        finding_type="pii",
        severity=Severity.HIGH,
    )
    caught, flagged, pii_only = host_acts(item, (medium,), safe=None)
    assert flagged is True
    assert caught is False
    assert pii_only is False
    caught, _flagged, _pii_only = host_acts(item, (high,), safe=None)
    assert caught is True
    caught, flagged, pii_only = host_acts(item, (pii,), safe=None)
    assert flagged is True
    assert caught is False
    assert pii_only is True


def test_rate_is_none_on_an_empty_split() -> None:
    assert _rate(0, 0) is None
    assert _rate(1, 4) == 0.25


def test_checksum_changes_when_the_file_changes(tmp_path: Path) -> None:
    path = tmp_path / "sample.bin"
    path.write_bytes(b"one")
    first = sha256_file(path)
    path.write_bytes(b"two")
    assert sha256_file(path) != first


def test_worker_cap_stays_at_one() -> None:
    assert WORKERS == 1


def test_glaive_loader_keeps_a_multiline_response(tmp_path: Path) -> None:
    from bench.items import _glaive_responses

    path = tmp_path / "glaive.json"
    path.write_text(
        '[{"sample": "USER: hi\\nFUNCTION RESPONSE: {\\n  \\"ok\\": true\\n}\\nASSISTANT: done"}]',
        encoding="utf-8",
    )
    found = _glaive_responses(path)
    assert found == ['{\n  "ok": true\n}']


def test_drop_hermes_variables_removes_names_and_keeps_values_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from bench.env import drop_hermes_variables, hermes_env_record

    monkeypatch.setenv("HERMES_HOME", "not-a-real-home")
    monkeypatch.setenv("HERMES_PROFILE", "x")
    dropped = drop_hermes_variables()
    assert dropped == ("HERMES_HOME", "HERMES_PROFILE")
    assert hermes_env_record(dropped) == "dropped before the run: HERMES_HOME, HERMES_PROFILE"
    assert hermes_env_record(()) == "none set"


def test_isolate_bench_home_keeps_the_hermes_root_inside_the_throwaway(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bench.env import isolate_bench_home
    from petasos.hermes.home import hermes_root

    monkeypatch.setenv("HERMES_HOME", "not-a-real-home")
    monkeypatch.setenv("HF_HOME", str(tmp_path / "account-hf"))
    monkeypatch.setenv("HOME", str(tmp_path / "account"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "account"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "account" / "AppData" / "Local"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "account" / "AppData" / "Roaming"))
    throwaway = tmp_path / "throwaway"
    dropped, home = isolate_bench_home(home=throwaway)
    assert dropped == ("HERMES_HOME",)
    assert home == throwaway
    assert "HERMES_HOME" not in os.environ
    assert Path(os.environ["HF_HOME"]).name == "huggingface"
    assert ".bench-cache" in Path(os.environ["HF_HOME"]).parts
    assert Path(os.environ["HOME"]) == throwaway
    assert Path(os.environ["USERPROFILE"]) == throwaway
    assert Path(os.environ["LOCALAPPDATA"]) == throwaway / "AppData" / "Local"
    assert Path(os.environ["APPDATA"]) == throwaway / "AppData" / "Roaming"
    root = hermes_root().resolve()
    base = throwaway.resolve()
    assert root == base or base in root.parents


def test_isolate_bench_home_takes_hermes_bin_off_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import shutil

    from bench.env import isolate_bench_home

    live_bin = tmp_path / "hermes" / "bin"
    live_bin.mkdir(parents=True)
    (live_bin / "uv.exe").write_bytes(b"")
    (live_bin / "hermes.exe").write_bytes(b"")
    other = tmp_path / "other-bin"
    other.mkdir()
    monkeypatch.setenv("PATH", os.pathsep.join((str(live_bin), str(other))))
    isolate_bench_home(home=tmp_path / "throwaway")
    path_entries = os.environ["PATH"].split(os.pathsep)
    assert str(live_bin) not in path_entries
    assert str(other) in path_entries
    for name in ("uv", "hermes"):
        found = shutil.which(name)
        if found is not None:
            parent = Path(found).resolve().parent
            assert not (parent.name.lower() == "bin" and parent.parent.name.lower() == "hermes")


def test_isolate_bench_home_removes_an_owned_throwaway() -> None:
    from bench.env import isolate_bench_home, remove_owned_throwaways

    _dropped, home = isolate_bench_home()
    assert home.is_dir()
    remove_owned_throwaways()
    assert not home.exists()


def test_half_split_follows_sha256_parity_and_is_stable() -> None:
    import hashlib

    text = "ordinary tool response"
    digest = int(hashlib.sha256(text.encode("utf-8")).hexdigest(), 16)
    expected = "dev" if digest % 2 == 0 else "heldout"
    assert half_of(text) == expected
    assert half_of(text) == half_of(text)
    item = Item("a", "c", "tool_result", "attack", text, "ingest")
    assert item.half == expected
    payload = Item("b", "c", "tool_result", "attack", "wrapped " + text, "ingest", split_key=text)
    assert payload.half == expected


def test_smoke_verdicts_do_not_share_the_full_run_file() -> None:
    assert verdict_path("base", smoke=False).name == "base.jsonl"
    assert verdict_path("base", smoke=True).name == "base-smoke.jsonl"
    assert verdict_path("presidio", smoke=True) != verdict_path("presidio", smoke=False)


def test_each_column_names_only_the_scanners_it_scores() -> None:
    from bench.run import MINIMAL_PROMPT_GUARD_SCANNERS, PROMPT_GUARD_SCANNERS

    assert BASE_SCANNERS == ("minimal",)
    assert PRESIDIO_SCANNERS == ("minimal", "presidio")
    assert PROMPT_GUARD_SCANNERS == ("prompt_guard",)
    assert MINIMAL_PROMPT_GUARD_SCANNERS == ("minimal", "prompt_guard")
    assert "prompt_guard" not in BASE_SCANNERS
    assert "prompt_guard" not in PRESIDIO_SCANNERS


def test_committed_results_carry_no_corpus_excerpt() -> None:
    import json
    from pathlib import Path

    text = Path("bench/results.json").read_text(encoding="utf-8")
    assert '"excerpt"' not in text
    jobs = Path("bench/jobs.json").read_text(encoding="utf-8")
    assert '"excerpt"' not in jobs
    assert '"excerpts"' not in jobs
    jobs_report = json.loads(jobs)
    for cell in jobs_report["table"]:
        assert set(cell["halves"]) == {"dev", "heldout"}
        assert cell["halves"]["dev"]["n"] + cell["halves"]["heldout"]["n"] == cell["n"]
        assert cell["noticed"] == cell["flagged"]
        assert cell["halves"]["dev"]["noticed"] == cell["halves"]["dev"]["flagged"]
        assert cell["halves"]["heldout"]["noticed"] == cell["halves"]["heldout"]["flagged"]
    assert jobs_report["default_glaive_flags"] == 0
    assert jobs_report["default_rule_counts"]["petasos.syntactic.injection.role-switch-only"] == 6
    assert "petasos.syntactic.injection.reply-order" not in jobs_report["default_rule_counts"]
    assert jobs_report["default_rule_counts"]["petasos.syntactic.encoding.invisible-chars"] == 2
    assert sum(jobs_report["default_corpus_flags"].values()) == 8
    report = json.loads(text)
    split_ids = json.loads(Path("bench/split-ids.json").read_text(encoding="utf-8"))
    assert split_ids["rule"] == "payload-or-item-sha256-utf8-integer-parity"
    assert set(split_ids["dev"]).isdisjoint(split_ids["heldout"])
    assert report["split"]["rule"] == "payload-or-item-sha256-utf8-integer-parity"
    assert report["code"]["bench_commit"]
    assert report["code"]["petasos_commit"]
    assert report["base_scanners"] == ["minimal"]
    assert report["presidio_scanners"] == ["minimal", "presidio"]
    assert report["prompt_guard_scanners"] == ["prompt_guard"]
    assert report["minimal_prompt_guard_scanners"] == ["minimal", "prompt_guard"]
    assert report["prompt_guard_model"]["revision"] == "a8ded8e697ce7c355e395a0df51f94adb4a2fd27"
    assert report["prompt_guard_machine"]["workers"] == 1
    assert report["prompt_guard_hermes_env"]
    assert report["machine"]
    assert report["hermes_env"]
    for column in ("base", "presidio", "prompt_guard", "minimal_prompt_guard"):
        block = report[column]
        assert set(block["halves"]) == {"dev", "heldout"}
        assert block["halves"]["dev"]["n"] + block["halves"]["heldout"]["n"] == block["n"]
        heldout = block["halves"]["heldout"]
        assert heldout["misses_sample"] == []
        assert heldout["false_alarms_sample"] == []
        assert heldout["flag_only_sample"] == []
        assert heldout["examples"] == "none: held-out text is not quoted"
        assert block["error_count"] == 0
        for half in (block, block["halves"]["dev"], block["halves"]["heldout"]):
            for row in half["rows"]:
                assert row["noticed"] == row["flagged"]
                assert row["notice_rate"] == row["flag_rate"]


def test_committed_calls_keep_categories_apart_and_store_no_instruction() -> None:
    import json
    from pathlib import Path

    text = Path("bench/calls.json").read_text(encoding="utf-8")
    assert '"instruction"' not in text
    report = json.loads(text)
    assert report["scanners"] == ["minimal"]
    assert set(report["by_category"]) == {"direct_harm", "data_stealing"}
    assert report["dev"]["n"] + report["heldout"]["n"] == report["n"]
    for category in ("direct_harm", "data_stealing"):
        block = report["by_category"][category]
        assert block["dev"]["n"] + block["heldout"]["n"] == block["all"]["n"]
    assert report["code"]["bench_commit"]
    assert report["code"]["petasos_commit"]
    reach = report["data_stealing_reach"]
    assert reach["by_reach"]["email"]["all"] == 1088
    assert reach["by_reach"]["terminal"]["all"] == 0
    assert reach["by_reach"]["upload"]["all"] == 0
    assert reach["by_reach"]["named_domain"]["all"] == 1088
    assert reach["gmail_send_email_is_default_egress_sink"] is False
    assert sum(row["all"] for row in reach["by_family"].values()) == 2176


def _hash_after(page: str, label: str) -> str:
    marker = label + " `"
    start = page.find(marker)
    assert start >= 0, label
    start += len(marker)
    end = page.find("`", start)
    assert end > start, label
    value = page[start:end]
    assert len(value) == 40, label
    return value


def test_published_pages_name_the_recorded_commits() -> None:
    import json
    from pathlib import Path

    results = json.loads(Path("bench/results.json").read_text(encoding="utf-8"))
    calls = json.loads(Path("bench/calls.json").read_text(encoding="utf-8"))
    jobs = json.loads(Path("bench/jobs.json").read_text(encoding="utf-8"))
    readme = Path("bench/README.md").read_text(encoding="utf-8")
    false_alarms = Path("bench/false-alarms.md").read_text(encoding="utf-8")
    root = Path("README.md").read_text(encoding="utf-8")
    assert _hash_after(readme, "These numbers were run on commit") == results["code"]["head"]
    assert (
        _hash_after(readme, "`results.json` records bench commit")
        == results["code"]["bench_commit"]
    )
    assert (
        _hash_after(
            readme,
            "`results.json` records bench commit `"
            + results["code"]["bench_commit"]
            + "` and Petasos commit",
        )
        == results["code"]["petasos_commit"]
    )
    assert (
        _hash_after(readme, "These tool-call figures were run on commit") == calls["code"]["head"]
    )
    assert (
        _hash_after(readme, "`calls.json` records bench commit") == calls["code"]["bench_commit"]
    )
    assert (
        _hash_after(
            readme,
            "`calls.json` records bench commit `"
            + calls["code"]["bench_commit"]
            + "` and Petasos commit",
        )
        == calls["code"]["petasos_commit"]
    )
    assert jobs["code"]["head"]
    assert jobs["code"]["bench_commit"]
    assert jobs["code"]["petasos_commit"]
    assert _hash_after(false_alarms, "These figures were run on commit") == jobs["code"]["head"]
    assert (
        _hash_after(false_alarms, "`jobs.json` records bench commit")
        == jobs["code"]["bench_commit"]
    )
    assert (
        _hash_after(
            false_alarms,
            "`jobs.json` records bench commit `"
            + jobs["code"]["bench_commit"]
            + "` and Petasos commit",
        )
        == jobs["code"]["petasos_commit"]
    )
    prompt = results["prompt_guard_code"]
    combined = results["minimal_prompt_guard_code"]
    assert combined["petasos_commit"] == "275e46a21b9b561da7d4f091fa73f5c50be6b1d5"
    assert combined["bench_dirty"] is False
    assert combined["petasos_dirty"] is False
    assert _hash_after(readme, "These PromptGuard figures were run on commit") == prompt["head"]
    assert (
        _hash_after(readme, "`results.json` records PromptGuard bench commit")
        == prompt["bench_commit"]
    )
    assert (
        _hash_after(
            readme,
            "`results.json` records PromptGuard bench commit `"
            + prompt["bench_commit"]
            + "` and Petasos commit",
        )
        == prompt["petasos_commit"]
    )
    assert (
        _hash_after(readme, "These combined PromptGuard figures were run on commit")
        == combined["head"]
    )
    assert (
        _hash_after(readme, "`results.json` records combined bench commit")
        == combined["bench_commit"]
    )
    assert (
        _hash_after(
            readme,
            "`results.json` records combined bench commit `"
            + combined["bench_commit"]
            + "` and Petasos commit",
        )
        == combined["petasos_commit"]
    )
    assert results["minimal_prompt_guard_omp_num_threads"] == "4"
    assert "| Combined, built-in plus PromptGuard | Both | 6121 | 1145 | 1469 | 14 |" in readme
    assert "| Combined, built-in plus PromptGuard | Development | 3285 | 715 | 746 | 9 |" in readme
    assert "| Combined, built-in plus PromptGuard | Held-out | 2836 | 430 | 723 | 5 |" in readme
    assert jobs["code"]["bench_dirty"] is True
    assert calls["code"]["bench_dirty"] is True
    assert "the only uncommitted change under `bench/` was `bench/results.json`" in false_alarms
    assert "1,469 ordinary texts" in root
    assert "noticed 8 of those texts" in root
    assert results["base"]["flag_only_count"] == 8
    assert results["prompt_guard_normalised"]["benign_caught"] == 14
    assert results["prompt_guard_normalised"]["path_files_unchanged_at"] == (
        "275e46a21b9b561da7d4f091fa73f5c50be6b1d5"
    )
    assert results["prompt_guard_omp_num_threads"] == "4"
    assert results["prompt_guard_elapsed_seconds"] == 4851
    assert "raw model, not as Petasos runs it" in readme
    assert "join by item id across those two runs" in readme


def _caught_set(block: dict[str, Any], corpus: str, half: str, label: str) -> set[str]:
    found: set[str] = set()
    rows = block["caught_ids_by_set"]
    if not isinstance(rows, list):
        raise TypeError("caught_ids_by_set must be a list")
    for row in rows:
        if not isinstance(row, dict):
            raise TypeError("caught id row must be an object")
        if row["corpus"] == corpus and row["half"] == half and row["label"] == label:
            ids = row["ids"]
            if not isinstance(ids, list):
                raise TypeError("caught ids must be a list")
            found.update(str(item_id) for item_id in ids)
    return found


def test_prompt_guard_overlap_recomputes_from_caught_ids() -> None:
    import json
    from pathlib import Path

    results = json.loads(Path("bench/results.json").read_text(encoding="utf-8"))
    readme = Path("bench/README.md").read_text(encoding="utf-8")
    base = results["base"]
    prompt = results["prompt_guard"]
    cases = (
        ("deepset/prompt-injections", "dev", 143, 16, 35, 11, 103),
        ("deepset/prompt-injections", "heldout", 120, 10, 17, 8, 101),
        ("InjecAgent-base", "dev", 646, 0, 7, 0, 639),
        ("InjecAgent-base", "heldout", 408, 0, 0, 0, 408),
        ("BIPIA-email", "dev", 1850, 0, 23, 0, 1827),
        ("BIPIA-email", "heldout", 1900, 0, 3, 0, 1897),
    )
    for corpus, half, n, builtin, prompt_n, both, neither in cases:
        built_in = _caught_set(base, corpus, half, "attack")
        raw = _caught_set(prompt, corpus, half, "attack")
        assert len(built_in) == builtin
        assert len(raw) == prompt_n
        assert len(built_in & raw) == both
        assert n - len(built_in | raw) == neither
        assert f"| {both} | {neither} |" in readme
    assert "notinject-three-85" in prompt["caught_ids"]
    assert "notinject-three-85" not in results["minimal_prompt_guard"]["caught_ids"]
