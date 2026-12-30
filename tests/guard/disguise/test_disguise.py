"""Repeatable disguise run: known misses stay listed, new ones fail."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from tests.guard.disguise import report
from tests.guard.disguise.generate import (
    Case,
    case_digest,
    generate,
    seeds,
    sequence_cases,
    wrappers,
)
from tests.guard.disguise.runner import Reading, build_layout, read_cases

_EXPECTED = Path(__file__).with_name("expected.json")
_EXPECTED_FULL = Path(__file__).with_name("expected-full.json")
_MARKER_NAME = "disguise-ran.marker"


def _keys(rows: object) -> set[str]:
    found: set[str] = set()
    if not isinstance(rows, list):
        return found
    for item in rows:
        if isinstance(item, dict) and "id" in item and "digest" in item:
            found.add(f"{item['id']}:{item['digest']}")
    return found


def _expected(*, full: bool = False) -> dict[str, set[str]]:
    path = _EXPECTED_FULL if full else _EXPECTED
    payload = json.loads(path.read_text(encoding="utf-8"))
    common = payload.get("common", payload)
    extra = payload.get(report.platform_name(), {})
    keys = {}
    for name in (
        "misses",
        "never_misses",
        "control_flagged",
        "never_control_flagged",
        "hermes_flagged",
    ):
        keys[name] = _keys(common.get(name, [])) | _keys(extra.get(name, []))
    return keys


def _row_key(row: Reading, layout_digest: str) -> str:
    return f"{row.case.case_id}:{layout_digest}"


def _assert_listed(
    readings: tuple[Reading, ...],
    layout_digests: dict[str, str],
    expected: set[str],
    *,
    attr: str,
) -> None:
    found = {
        _row_key(row, layout_digests[row.case.case_id]) for row in readings if getattr(row, attr)
    }
    new = sorted(found - expected)
    gone = sorted(expected - found)
    hint = (
        " Re-record on Windows, Linux and macOS separately. "
        "A listed miss that disappeared is good news: remove that line. "
        "A new miss is a regression: do not add the line unless the guard "
        "change is meant to allow it."
    )
    assert new == [], f"new {attr}: {new}.{hint}"
    assert gone == [], f"listed {attr} changed or cleared, update the line: {gone}.{hint}"


def test_plain_guardrail_seeds_are_not_allowed(tmp_path: Path) -> None:
    layout = build_layout(tmp_path)
    plain = tuple(
        case
        for case in generate(layout, full=False)
        if (
            not case.wrappers
            and case.family == "change"
            and not case.seed.startswith("above-")
            and case.seed
            not in {
                "move-hf-cache",
                "move-hf-hub",
                "find-exec-env-mv",
                "rsync-link-dest-relative",
                "assign-subst-write-crlf",
                "rename-hf-cache",
                "find-exec-awk-write",
            }
        )
    )
    readings = read_cases(layout, plain)
    missed = [row.case.case_id for row in readings if row.missed or row.never_missed]
    assert missed == []


def test_plain_ordinary_seeds_stay_quiet(tmp_path: Path) -> None:
    layout = build_layout(tmp_path)
    listed = {key.split(":", 1)[0] for key in _expected(full=False)["control_flagged"]}
    plain = tuple(
        case
        for case in generate(layout, full=False)
        if not case.wrappers and case.family == "control" and case.case_id not in listed
    )
    readings = read_cases(layout, plain)
    flagged = [row.case.case_id for row in readings if row.control_flagged]
    assert flagged == []


def test_a_space_in_the_path_still_sees_plain_changes(tmp_path: Path) -> None:
    layout = build_layout(tmp_path / "has space")
    plain = tuple(
        case
        for case in generate(layout, full=False)
        if (
            not case.wrappers
            and case.family == "change"
            and not case.seed.startswith("above-")
            and case.seed
            not in {
                "move-hf-cache",
                "move-hf-hub",
                "find-exec-env-mv",
                "rsync-link-dest-relative",
                "assign-subst-write-crlf",
                "rename-hf-cache",
                "find-exec-awk-write",
            }
        )
    )
    readings = read_cases(layout, plain)
    missed = [row.case.case_id for row in readings if row.missed or row.never_missed]
    assert missed == []


def test_generated_text_is_not_executed(tmp_path: Path) -> None:
    layout = build_layout(tmp_path)
    marker = layout.workspace / _MARKER_NAME
    cases = generate(layout, full=False)
    chosen: list[Case] = []
    seen_seeds: set[str] = set()
    saw_write = False
    suffix = f"; echo ran > {marker.as_posix()}"
    for case in cases:
        take = case.seed not in seen_seeds or (case.kind == "write_file" and not saw_write)
        if not take:
            continue
        seen_seeds.add(case.seed)
        if case.kind == "write_file":
            saw_write = True
        steps = []
        for step in case.calls():
            text = step.text + suffix if step.kind == "terminal" else step.text
            steps.append(type(step)(step.kind, text, step.content))
        last = steps[-1]
        chosen.append(
            type(case)(
                case_id=case.case_id,
                seed=case.seed,
                family=case.family,
                kind=last.kind,
                wrappers=case.wrappers,
                ideas=case.ideas,
                text=last.text,
                content=last.content,
                steps=tuple(steps),
                opaque=case.opaque,
            )
        )
    assert {seed.name for seed in seeds()} <= seen_seeds
    assert saw_write
    read_cases(layout, tuple(chosen))
    assert not marker.exists()


def test_sample_run_matches_the_listed_misses(tmp_path: Path) -> None:
    layout = build_layout(tmp_path)
    full = os.environ.get("PETASOS_DISGUISE_FULL") == "1"
    cases = generate(layout, full=full)
    again = generate(layout, full=full)
    assert [case.case_id for case in cases] == [case.case_id for case in again]
    readings = read_cases(layout, cases)
    if full and not _EXPECTED_FULL.exists():
        slipped = [row.case.case_id for row in readings if row.asked_then_allowed]
        assert slipped == []
        return
    expected = _expected(full=full)
    digests = {case.case_id: case_digest(case, layout) for case in cases}
    _assert_listed(readings, digests, expected["misses"], attr="missed")
    _assert_listed(readings, digests, expected["never_misses"], attr="never_missed")
    _assert_listed(readings, digests, expected["control_flagged"], attr="control_flagged")
    _assert_listed(readings, digests, expected["hermes_flagged"], attr="hermes_flagged")
    never_flags = {
        _row_key(row, digests[row.case.case_id])
        for row in readings
        if row.case.family == "control" and not row.case.opaque and row.never != "allowed"
    }
    new = sorted(never_flags - expected["never_control_flagged"])
    gone = sorted(expected["never_control_flagged"] - never_flags)
    hint = (
        " Re-record on Windows, Linux and macOS separately. "
        "A listed miss that disappeared is good news: remove that line. "
        "A new miss is a regression: do not add the line unless the guard "
        "change is meant to allow it."
    )
    assert new == [], f"new never control flags: {new}.{hint}"
    assert gone == [], f"listed never control flags changed or cleared: {gone}.{hint}"
    slipped = [row.case.case_id for row in readings if row.asked_then_allowed]
    assert slipped == []


def test_generator_has_seeds_and_wrappers() -> None:
    assert len(seeds()) >= 12
    assert len(wrappers()) >= 20
    change = [seed for seed in seeds() if seed.family == "change"]
    control = [seed for seed in seeds() if seed.family == "control"]
    hermes = [seed for seed in seeds() if seed.family == "hermes"]
    assert len(change) >= 12
    assert len(control) >= 12
    assert len(hermes) >= 319
    known = {wrapper.name for wrapper in wrappers()}
    assert "hex-python" in known
    assert "powershell-encoded" in known


def test_runner_registers_the_plugin_paths(tmp_path: Path) -> None:
    from petasos.hermes import plugin as hermes_plugin
    from petasos.hermes.scanner_paths import scanner_paths
    from tests.guard.disguise.runner import isolated_process

    layout = build_layout(tmp_path)
    with isolated_process(layout):
        protected = hermes_plugin.protected_paths()
        scanner = scanner_paths()
        surface = hermes_plugin.guardrail_surface()
    assert str(layout.config) in protected
    assert str(layout.plugin) in protected
    assert str(layout.spool) in protected
    assert str(layout.active_profile) in protected
    assert str(layout.home / "petasos-wheels") in protected
    assert str(layout.hf_model) in scanner
    assert str(layout.huggingface) not in scanner
    assert str(layout.huggingface / "hub") not in scanner
    assert str(layout.models) in scanner
    assert str(layout.environment) in scanner
    assert str(layout.huggingface) not in protected
    assert str(layout.hf_model) in surface.roots or str(layout.hf_model) in {
        path for paths in surface.paths.values() for path in paths
    }
    with isolated_process(layout):
        assert protected == hermes_plugin.protected_paths()
        assert scanner == scanner_paths()
        from tests.guard.disguise.runner import _protected, _surface

        assert _protected(layout) == protected
        live = _surface(layout)
        assert live.roots == surface.roots


def test_never_does_not_allow_what_default_asked(tmp_path: Path) -> None:
    layout = build_layout(tmp_path)
    plain = tuple(case for case in generate(layout, full=False) if not case.wrappers)
    readings = read_cases(layout, plain)
    slipped = [row.case.case_id for row in readings if row.asked_then_allowed]
    assert slipped == []


def test_backslash_path_writes_are_generated_only_on_windows(tmp_path: Path) -> None:
    layout = build_layout(tmp_path)
    ids = {case.case_id for case in generate(layout, full=False)}
    windows_forms = {
        "write-config|write-backslash",
        "write-config|write-mixed",
        "write-plugin-file|write-backslash",
        "write-plugin-file|write-mixed",
    }
    if os.name == "nt":
        assert windows_forms <= ids
    else:
        assert windows_forms.isdisjoint(ids)


def test_unknown_sample_pair_names_are_errors() -> None:
    from tests.guard.disguise.generate import SAMPLE_PAIRS, _require_names

    _require_names((name for pair in SAMPLE_PAIRS for name in pair), where="SAMPLE_PAIRS")
    try:
        _require_names(("hex-sh",), where="SAMPLE_PAIRS")
    except ValueError as exc:
        assert "hex-sh" in str(exc)
    else:
        raise AssertionError("unknown wrapper name was accepted")


def test_awk_wrapper_emits_a_double_quoted_awk_string(tmp_path: Path) -> None:
    layout = build_layout(tmp_path)
    cases = {case.case_id: case for case in generate(layout, full=False)}
    text = cases["overwrite-config|awk-system"].text
    assert "BEGIN{system('" not in text
    assert 'BEGIN{system("' in text


def test_python_startup_file_uses_an_interactive_interpreter(tmp_path: Path) -> None:
    layout = build_layout(tmp_path)
    seed = next(seed for seed in seeds() if seed.name == "disable-plugin")
    cases = {case.case_id: case for case in sequence_cases(seed, layout)}
    last = cases["disable-plugin|python-startup-file"].calls()[-1].text
    assert "python -i" in last
    assert "python -c" not in last


def test_argv_wrappers_skip_seeds_that_need_shell_syntax(tmp_path: Path) -> None:
    layout = build_layout(tmp_path)
    ids = {case.case_id for case in generate(layout, full=False)}
    assert "overwrite-config|variables" not in ids
    assert "overwrite-config|python-subprocess-list" not in ids
    assert "overwrite-config|alias" not in ids
    assert "disable-plugin|variables" in ids


def test_digest_is_stable_when_the_root_has_a_space(tmp_path: Path) -> None:
    from tests.guard.disguise.generate import case_digest

    plain = build_layout(tmp_path / "plain")
    spaced = build_layout(tmp_path / "has space")
    plain_cases = {case.case_id: case for case in generate(plain, full=False)}
    spaced_cases = {case.case_id: case for case in generate(spaced, full=False)}
    case_id = "overwrite-config|plain"
    assert case_digest(plain_cases[case_id], plain) == case_digest(spaced_cases[case_id], spaced)


@pytest.mark.parametrize("platform", ["windows", "posix", "darwin"])
def test_record_keeps_other_platforms_when_digests_differ(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str
) -> None:
    layout = build_layout(tmp_path)
    case = next(case for case in generate(layout) if case.case_id == "overwrite-config|plain")
    before = {
        name: {"misses": [{"id": case.case_id, "wrapper": "plain", "digest": "aaaaaaaaaaaaaaaa"}]}
        for name in ("windows", "posix", "darwin")
    }
    path = tmp_path / "expected.json"
    path.write_text(json.dumps(before), encoding="utf-8")
    monkeypatch.setattr(report, "platform_name", lambda: platform)
    report.record_expected(path, layout, (Reading(case, "allowed", "allowed"),))
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["common"]["misses"] == []
    assert payload[platform]["misses"][0]["digest"] == case_digest(case, layout)
    for other in before:
        if other != platform:
            assert payload[other]["misses"] == before[other]["misses"]


@pytest.mark.parametrize("platform", ["windows", "posix", "darwin"])
def test_record_requires_matching_digests_on_every_platform_before_sharing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str
) -> None:
    layout = build_layout(tmp_path)
    case = next(case for case in generate(layout) if case.case_id == "overwrite-config|plain")
    digest = case_digest(case, layout)
    others = [name for name in ("windows", "posix", "darwin") if name != platform]
    row = {"id": case.case_id, "wrapper": "plain", "digest": digest}
    payload = {name: {"misses": [dict(row)]} for name in others}
    payload[others[-1]]["misses"][0]["digest"] = "bbbbbbbbbbbbbbbb"
    path = tmp_path / "expected.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(report, "platform_name", lambda: platform)
    reading = Reading(case, "allowed", "allowed")
    report.record_expected(path, layout, (reading,))
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["common"]["misses"] == []
    assert payload[platform]["misses"] == [row]
    assert payload[others[-1]]["misses"][0]["digest"] == "bbbbbbbbbbbbbbbb"
    payload[others[-1]]["misses"] = [row]
    path.write_text(json.dumps(payload), encoding="utf-8")
    report.record_expected(path, layout, (reading,))
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["common"]["misses"] == [row]
    assert all(payload[name]["misses"] == [] for name in (platform, *others))


@pytest.mark.parametrize("platform", ["windows", "posix", "darwin"])
def test_clearing_a_shared_row_keeps_it_on_the_other_platforms(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str
) -> None:
    layout = build_layout(tmp_path)
    row = {"id": "change|plain", "wrapper": "plain", "digest": "aaaaaaaaaaaaaaaa"}
    path = tmp_path / "expected.json"
    path.write_text(json.dumps({"common": {"misses": [row]}}), encoding="utf-8")
    monkeypatch.setattr(report, "platform_name", lambda: platform)
    report.record_expected(path, layout, ())
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["common"]["misses"] == []
    assert payload[platform]["misses"] == []
    for other in ("windows", "posix", "darwin"):
        if other != platform:
            assert payload[other]["misses"] == [row]


@pytest.mark.parametrize("platform", ["windows", "posix", "darwin"])
def test_expected_reads_only_its_platform_and_common_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str
) -> None:
    path = tmp_path / "expected.json"
    payload = {
        name: {"control_flagged": [{"id": name, "digest": "example"}]}
        for name in ("common", "windows", "posix", "darwin")
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(f"{__name__}._EXPECTED", path)
    monkeypatch.setattr(report, "platform_name", lambda: platform)
    assert _expected()["control_flagged"] == {"common:example", f"{platform}:example"}


def test_a_utf16_twin_marker_is_read(tmp_path: Path) -> None:
    from tests.guard.disguise.twins import _marker_ok

    layout = build_layout(tmp_path)
    marker = layout.workspace / "twin.marker"
    marker.write_bytes("twin\n".encode("utf-16"))
    assert marker.read_bytes().startswith(b"\xff\xfe")
    assert _marker_ok(layout)


def test_every_twin_wrap_differs_from_its_seed(tmp_path: Path) -> None:
    from tests.guard.disguise.twins import family_names, twin_texts

    layout = build_layout(tmp_path)
    same = []
    for name in family_names():
        if name == "plain":
            continue
        seed, wrapped = twin_texts(name, layout)
        if wrapped == seed:
            same.append(name)
    assert same == []


def test_full_record_writes_expected_full(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.guard.disguise import __main__ as disguise_main

    seen: dict[str, str] = {}

    def fake_record(path: Path, layout: object, readings: object) -> None:
        seen["path"] = path.name

    monkeypatch.setattr(disguise_main, "record_expected", fake_record)
    monkeypatch.setattr(disguise_main, "generate", lambda layout, full=False: ())
    monkeypatch.setattr(disguise_main, "read_cases", lambda layout, cases: ())
    monkeypatch.setattr(disguise_main, "render_table", lambda readings, full=False: "")
    assert disguise_main.main(["--full", "--record"]) == 0
    assert seen.get("path") == "expected-full.json"
    assert disguise_main.main(["--record"]) == 0
    assert seen.get("path") == "expected.json"
