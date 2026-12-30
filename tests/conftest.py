"""Provide isolated homes, asyncio execution and backend qualification fixtures."""

from __future__ import annotations

import importlib
import inspect
import itertools
import os
import sys
import types
import weakref
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path


@pytest.fixture
def identity_redactor(monkeypatch: pytest.MonkeyPatch) -> None:
    """Opt-in host seam for noncredential tests with synthetic, secret-free text.

    Credential tests install their own redactor or explicitly test its absence.
    """
    redactor = types.ModuleType("agent.redact")
    redactor.redact_sensitive_text = lambda text, **_kwargs: text  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "agent", types.ModuleType("agent"))
    monkeypatch.setitem(sys.modules, "agent.redact", redactor)


@pytest.fixture(autouse=True)
def secret_scope(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """Every test reads Hermes secrets through a fake route: ``<home>/.env`` per profile."""
    from tests.hermes.secret_scope_fake import install_secret_scope

    return install_secret_scope(monkeypatch)


@pytest.fixture(autouse=True)
def _default_token_reader() -> Iterator[None]:
    """Each test starts and ends with the environment token reader."""
    from petasos.scanners.credentials import install_token_reader

    install_token_reader(None)
    yield
    install_token_reader(None)


@pytest.fixture(autouse=True)
def engine_job_totals(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[object]]:
    """How many processes each Semgrep engine's job on Windows ever held.

    More than one fails the test, whether or not cleanup succeeded. The engine has no
    console, so a console program it started would open a window. Only jobs of the
    engine itself count: other tests start helpers on purpose. macOS keeps no such
    count, so the list stays empty there.
    """
    totals: list[object] = []
    engine = os.environ.get("SEMGREP_ENGINE_PATH")
    if sys.platform == "win32" and engine:
        from petasos.scanners.semgrep.process import _WindowsChild

        start, cleaned = _WindowsChild.__init__, _WindowsChild.cleaned
        engines: weakref.WeakSet[_WindowsChild] = weakref.WeakSet()

        def recorded_start(child: _WindowsChild, argv: list[str], root: Path) -> None:
            if os.path.basename(argv[0]) == os.path.basename(engine):
                engines.add(child)
            start(child, argv, root)

        def recorded_cleaned(child: _WindowsChild) -> bool:
            result = cleaned(child)
            if child in engines:
                totals.append(child._last_cleanup_state["total"])
            return result

        monkeypatch.setattr(_WindowsChild, "__init__", recorded_start)
        monkeypatch.setattr(_WindowsChild, "cleaned", recorded_cleaned)
    yield totals
    assert all(total in (0, 1) for total in totals), totals


def drop_inherited_hermes_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ``HERMES_*`` variable the test process inherited."""
    for name in [key for key in os.environ if key.upper().startswith("HERMES_")]:
        monkeypatch.delenv(name, raising=False)


def drop_hermes_folders_from_path(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove each ``PATH`` entry that is a Hermes ``bin`` folder or is inside a Hermes home.

    Hermes can put its own ``hermes`` and ``uv`` first on ``PATH``, and a test that starts
    one by name would run the real installation's copy. Entries are judged by their text:
    looking into them would be the thing no test may do. Call it before the account
    folders move and before ``HERMES_HOME`` is dropped.
    """
    home = os.path.expanduser("~")
    local = os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
    roots = [os.path.join(home, ".hermes"), os.path.join(local, "hermes")]
    if os.environ.get("HERMES_HOME"):
        roots.append(os.environ["HERMES_HOME"])
    inside = tuple(os.path.normcase(os.path.abspath(root)) + os.sep for root in roots)

    def is_hermes(entry: str) -> bool:
        folder = os.path.normcase(os.path.abspath(entry.strip('"'))) + os.sep
        parts = folder.lower().split(os.sep)
        return folder.startswith(inside) or (
            parts[-2] == "bin" and parts[-3] in ("hermes", ".hermes")
        )

    entries = os.environ.get("PATH", "").split(os.pathsep)
    kept = [entry for entry in entries if not (entry and is_hermes(entry))]
    if kept != entries:
        monkeypatch.setenv("PATH", os.pathsep.join(kept))


@pytest.fixture(scope="session")
def _new_folder(tmp_path_factory: pytest.TempPathFactory) -> Callable[[], Path]:
    """Make an empty folder that no other test has.

    ``mktemp`` finds the next free number by listing every folder there is. With two
    folders for each of 11,000 tests that was a third of the run.
    """
    parent = tmp_path_factory.mktemp("t")
    numbers = itertools.count()

    def new() -> Path:
        folder = parent / str(next(numbers))
        folder.mkdir(mode=0o700)
        return folder

    return new


@pytest.fixture(autouse=True)
def _isolate_account_home(
    _new_folder: Callable[[], Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Give every test a throwaway home directory.

    A guard built without its own paths finds the Hermes home from the
    account's home directory. Under the real one that reads the profile
    pointer and lists the profiles of whatever Hermes is installed for this
    account. No test may depend on that installation, or look at it.

    Model caches are found through the home too, so the cache a real-backend
    test needs is named before the home changes.

    A machine with Hermes installed can export ``HERMES_HOME`` and other
    ``HERMES_*`` variables to every shell. Those name the real installation
    directly, whatever the home directory is, so they are dropped first. A
    test that needs one sets it itself. ``PATH`` can lead there too.
    """
    drop_hermes_folders_from_path(monkeypatch)
    drop_inherited_hermes_variables(monkeypatch)
    if not os.environ.get("HF_HOME"):
        cache = os.path.join(os.path.expanduser("~"), ".cache", "huggingface")
        monkeypatch.setenv("HF_HOME", cache)
    home = _new_folder()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    if os.environ.get("LOCALAPPDATA"):
        monkeypatch.setenv("LOCALAPPDATA", str(home / "AppData" / "Local"))


@pytest.fixture(autouse=True)
def _isolate_enforcement_spool(_new_folder: Callable[[], Path]) -> Iterator[None]:
    """Point the module-level spool writer at a throwaway file for every test.

    The console used to install the resolver on import. Tests that still call
    ``emit_enforcement_event`` without a path must not touch a real Hermes home.
    """
    import petasos.enforce.events as events
    import petasos.hermes.home as paths

    def _set_override(path: str | None) -> None:
        paths._SPOOL_PATH_OVERRIDE = path

    events.install_spool_resolver(paths.spool_path, _set_override)
    saved_override = paths._SPOOL_PATH_OVERRIDE
    saved_cap = events.SPOOL_CAP_BYTES
    events._reset_events_state(str(_new_folder() / "enf.jsonl"))
    try:
        yield
    finally:
        paths._SPOOL_PATH_OVERRIDE = saved_override
        events.SPOOL_CAP_BYTES = saved_cap


@pytest.fixture()
def anyio_backend() -> str:
    """Select function-scoped asyncio without backend-id suffixes or trio fan-out."""
    return "asyncio"


def _item_class_name(item: pytest.Item) -> str | None:
    """Return the name of the test class owning ``item``, or None for module-level
    functions. ``cls`` is a ``pytest.Function`` attribute, absent on bare items."""
    cls = getattr(item, "cls", None)
    if cls is None:
        return None
    name: str = cls.__name__
    return name


def _would_skip(item: pytest.Item) -> bool:
    """Return whether an item has an unconditional or truthy conditional skip marker."""
    if item.get_closest_marker("skip") is not None:
        return True
    return any(mark.args and bool(mark.args[0]) for mark in item.iter_markers(name="skipif"))


def _enforce_nonskipping_lane(
    items: list[pytest.Item],
    *,
    env_flag: str,
    import_target: str,
    target_class: str,
    lane: str,
    prerequisite: Callable[[], None] | None = None,
) -> None:
    """Fail collection loudly if ``lane``'s real-backend class would skip.

    See docs/architecture/rationale.md, "Async test and CI lane constraints"."""
    if os.environ.get(env_flag) != "1":
        return

    try:
        importlib.import_module(import_target)
    except ImportError as exc:
        raise pytest.UsageError(
            f"{lane} lane requires the real backend extra, but importing "
            f"`{import_target}` (the symbol the scanner's _do_load loads) failed: "
            f"{exc}. Install the lane's extra (see .github/workflows/{lane}.yml)."
        ) from exc

    if prerequisite is not None:
        prerequisite()
    in_class = [item for item in items if _item_class_name(item) == target_class]
    if not in_class:
        raise pytest.UsageError(
            f"{lane} lane: {target_class} was not collected. "
            f"The non-weakref-able stdio path must run, not vanish."
        )

    would_skip = [item for item in in_class if _would_skip(item)]
    if would_skip:
        raise pytest.UsageError(
            f"{lane} lane: {target_class} is collected but {len(would_skip)} item(s) "
            f"would skip despite {import_target} being importable. "
            f"The lane must exercise the path, not skip it."
        )


@dataclass(frozen=True)
class NonSkippingLane:
    """Declare one backend whose real tests must run unskipped in its CI lane."""

    extra: str
    env_flag: str
    import_target: str
    target_class: str
    lane: str
    prerequisite: Callable[[], None] | None = None


def _require_semgrep() -> None:
    import asyncio
    import hashlib
    import json
    import time

    from petasos.scanners.semgrep import SemgrepLifecycleOwner, SemgrepScanner
    from petasos.scanners.semgrep.adapter import supported_platform

    engine, expected = (
        os.environ.get("SEMGREP_ENGINE_PATH"),
        os.environ.get("SEMGREP_ENGINE_SHA256"),
    )
    if not supported_platform() or not engine or not expected:
        raise pytest.UsageError(
            "Semgrep lane requires native Windows x64/macOS arm64 and path/hash"
        )
    diagnostics = ""
    try:
        with open(engine, "rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != expected.lower():
            raise ValueError("semgrep.engine_integrity")

        async def probe() -> None:
            nonlocal diagnostics
            async with SemgrepLifecycleOwner() as owner:
                scanner = SemgrepScanner(owner=owner, engine_path=engine, engine_sha256=expected)
                deadline = time.monotonic() + 6.5
                while (
                    scanner.availability()[1] == "semgrep.probe_pending"
                    and time.monotonic() < deadline
                ):
                    await asyncio.sleep(0.01)
                if not scanner.availability()[0]:
                    if scanner._lease is not None:
                        runtime = scanner._lease.runtime
                        with runtime.lock:
                            states = []
                            for job in tuple(runtime.active)[:12]:
                                failure = job.failure
                                child = failure.child if failure is not None else job.child
                                cause = failure.__cause__ if failure is not None else None
                                process = getattr(child, "process", None)
                                # Observe owned state without reaping children or including source,
                                # arguments or exception text.
                                states.append(
                                    {
                                        "native_failure": failure is not None,
                                        "worker_failure": job.cpu_failure is not None,
                                        "cause_type": type(cause).__name__ if cause else None,
                                        "cause_errno": cause.errno
                                        if isinstance(cause, OSError)
                                        else None,
                                        "reaped": getattr(child, "_reaped", None),
                                        "group_signal_complete": getattr(
                                            child, "_group_signal_complete", None
                                        ),
                                        "returncode": getattr(process, "returncode", None),
                                    }
                                )
                        diagnostics = "; owned_cleanup=" + json.dumps(states, sort_keys=True)
                    raise ValueError(scanner.availability()[1])

        asyncio.run(probe())
    except Exception as exc:
        import re

        code = str(exc)
        detail = code if re.fullmatch(r"(?:ScannerTimeout: )?semgrep\.[a-z_]+", code) else ""
        raise pytest.UsageError(
            f"Semgrep real-backend prerequisite failed: {detail or type(exc).__name__}"
            + diagnostics
        ) from exc


NONSKIPPING_LANES: tuple[NonSkippingLane, ...] = (
    NonSkippingLane(
        "semgrep",
        "PETASOS_REQUIRE_SEMGREP",
        "psutil",
        "TestSemgrepRealEngine",
        "extras-semgrep",
        _require_semgrep,
    ),
    NonSkippingLane(
        "semgrep", "PETASOS_REQUIRE_SEMGREP", "psutil", "TestSemgrepHeldOut", "extras-semgrep"
    ),
    *(
        (
            NonSkippingLane(
                "semgrep",
                "PETASOS_REQUIRE_SEMGREP",
                "psutil",
                "TestSemgrepWindowsEngine",
                "extras-semgrep",
            ),
        )
        if os.name == "nt"
        else ()
    ),
    NonSkippingLane(
        "presidio",
        "PETASOS_REQUIRE_PRESIDIO",
        "presidio_analyzer",
        "TestPresidioScannerIntegration",
        "extras-presidio",
    ),
    NonSkippingLane(
        "presidio",
        "PETASOS_REQUIRE_PRESIDIO",
        "presidio_analyzer",
        "TestPresidioTightenedDefault",
        "extras-presidio",
    ),
    NonSkippingLane(
        "presidio",
        "PETASOS_REQUIRE_PRESIDIO",
        "presidio_analyzer",
        "TestProfilePresidioScoping",
        "extras-presidio",
    ),
    # The lane builds its tokenizer and model from config without a token or model download.
    NonSkippingLane(
        "prompt-guard",
        "PETASOS_REQUIRE_PROMPT_GUARD",
        "transformers",
        "TestPromptGuardRealLibraries",
        "extras-prompt-guard",
    ),
)


# Tests that read the clock or sit out a short wait. They fail at random when other
# tests share their processor, so CI runs them on a runner of their own with a core
# each (``-m clock``) and everything else on every core (``-m "not clock"``). A test that
# compares elapsed time with a limit, or waits a second or two for a thread, belongs
# here. tests/test_architecture.py checks that every entry still names a test.
CLOCK_FILES = frozenset(
    {
        "tests/enforce/test_judge_time_limit.py",
        "tests/enforce/test_reading_time_limit.py",
        "tests/enforce/test_review_live_waits.py",
        "tests/enforce/test_runtime_close.py",
        "tests/guard/test_guardrail_cost.py",
    }
)
CLOCK_TESTS: dict[str, frozenset[str]] = {
    "tests/adversarial/pipeline/test_cancel_scan_residual.py": frozenset(
        {
            "test_cancel_frees_loop_and_pipeline_reusable",
        }
    ),
    "tests/adversarial/pipeline/test_scanner_timeout_breaker.py": frozenset(
        {
            "test_hanging_scanner_times_out_not_hangs",
        }
    ),
    "tests/adversarial/syntactic/test_agent_directive_rules.py": frozenset(
        {
            "test_latency_marker_dense_under_5ms",
            "test_redos_exotic_separator_flood_linear",
            "test_redos_marker_whitespace_flood_growth_ratio",
            "test_redos_newline_flood_growth_ratio",
        }
    ),
    "tests/adversarial/syntactic/test_injection_evasion.py": frozenset(
        {
            "test_redos_determiner_flood_growth_ratio",
            "test_redos_newline_flood_growth_ratio",
            "test_redos_patterns_bounded",
            "test_redos_with_flexible_whitespace",
        }
    ),
    "tests/enforce/test_enforcer.py": frozenset(
        {
            "test_eval_timeout_is_bounded_by_the_supplied_deadline",
        }
    ),
    "tests/enforce/test_closed_calls.py": frozenset(
        {
            "test_close_while_deciding_cannot_return_an_open_policy_allow",
        }
    ),
    "tests/enforce/test_reload_atomic.py": frozenset(
        {
            "test_a_reload_that_finds_the_pipeline_busy_is_applied_on_the_next_call",
        }
    ),
    "tests/enforce/test_replays.py": frozenset(
        {
            "test_slow_call_does_not_hold_up_an_unrelated_hook",
        }
    ),
    "tests/guard/test_guardrail_delta_review.py": frozenset(
        {
            "test_a_long_environment_join_costs_linear_time",
            "test_an_unclosed_quoted_argument_costs_linear_time",
        }
    ),
    "tests/guard/test_hermes_selfmod_parity.py": frozenset(
        {
            "test_long_commands_stay_linear",
        }
    ),
    "tests/guard/test_program_commands.py": frozenset(
        {
            "test_hostile_program_input_is_bounded_and_unread_text_is_reported",
            "test_percent_fields_without_a_conversion_do_not_stall_recognition",
            "test_reused_argument_words_are_bounded_before_joining",
            "test_reused_literal_commands_cannot_expand_without_limit",
            "test_text_bound_once_and_read_by_many_calls_is_bounded",
            "test_unclosed_percent_mapping_fields_do_not_stall_recognition",
        }
    ),
    "tests/guard/test_uploads.py": frozenset(
        {
            "test_the_reading_is_linear_in_the_command",
        }
    ),
    "tests/hermes/dashboard/test_review_routes.py": frozenset(
        {
            "test_status_assembly_does_not_block_the_loop",
        }
    ),
    "tests/hermes/test_doctor_models.py": frozenset(
        {
            "test_a_model_that_takes_too_long_to_read_does_not_hold_up_the_report",
            "test_an_unreadable_model_is_reported_in_time_wherever_the_look_stalls",
        }
    ),
    "tests/hermes/test_plugin.py": frozenset(
        {
            "test_hook_that_passed_registration_check_is_refused_after_close",
        }
    ),
    "tests/hermes/test_review_result_deadline.py": frozenset(
        {
            "test_result_wait_respects_current_host_deadline",
        }
    ),
    "tests/pipeline/test_ingest.py": frozenset(
        {
            "test_cancelled_real_inspect_never_starts_sweep",
        }
    ),
    "tests/pipeline/test_pipeline.py": frozenset(
        {
            "test_concurrent_execution",
        }
    ),
    "tests/scanners/minimal/test_credentials.py": frozenset(
        {
            "test_false_beginnings_of_a_key_cost_little",
            "test_hostile_text_costs_no_more_than_its_length",
        }
    ),
    "tests/scanners/minimal/test_false_alarms.py": frozenset(
        {
            "test_hostile_repetition_costs_in_proportion_to_length",
        }
    ),
    "tests/scanners/minimal/test_new_role.py": frozenset(
        {
            "test_hostile_repetition_costs_in_proportion_to_length",
        }
    ),
    "tests/scanners/minimal/test_override.py": frozenset(
        {
            "test_hostile_repetition_costs_in_proportion_to_length",
        }
    ),
    "tests/scanners/minimal/test_reply_order.py": frozenset(
        {
            "test_hostile_repetition_costs_in_proportion_to_length",
        }
    ),
    "tests/scanners/minimal/test_review_command_cost.py": frozenset(
        {
            "test_repeated_command_mentions_scale_linearly",
        }
    ),
    "tests/scanners/minimal/test_send_on.py": frozenset(
        {
            "test_hostile_repetition_costs_in_proportion_to_length",
        }
    ),
    "tests/scanners/semgrep/test_source.py": frozenset(
        {
            "test_million_character_dotted_input_has_bounded_candidate_cost",
            "test_million_character_header_fence_and_search_attacks_are_bounded",
        }
    ),
    "tests/scanners/test_prompt_guard_prepare.py": frozenset(
        {
            "test_terminal_prompt_does_not_echo_or_save_the_token",
        }
    ),
    "tests/session/test_taint.py": frozenset(
        {
            "test_taint_block_off_hot_path_cost",
        }
    ),
}


# Async tests that anyio's auto mode did not bind, found before ``-m`` drops anything,
# so tests/test_architecture.py sees the whole collection in every CI step.
UNBOUND_ASYNC_TESTS: pytest.StashKey[list[str]] = pytest.StashKey()


def _reads_the_clock(item: pytest.Item) -> bool:
    file, _, rest = item.nodeid.partition("::")
    name = rest.rpartition("::")[2].partition("[")[0]
    return file in CLOCK_FILES or name in CLOCK_TESTS.get(file, ())


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Mark the tests that read the clock, then guard the non-skipping extras lanes.

    ``NONSKIPPING_LANES`` is the single source of truth, also consumed by
    ``tests/test_ci_extras_lanes.py``. Adding a backend is one table row plus one
    ``extras-<extra>.yml`` lane, with no new control flow.
    Each lane is gated on its own ``PETASOS_REQUIRE_*`` env var, set only in that lane
    job's ``env`` block, so the default ``ci.yml`` lane and local dev keep the existing
    ``@skipif`` self-skip.

    Controller-gated as a SINGLE top-level check (DD): under ``pytest-xdist`` only the
    controller (which lacks a ``workerinput`` attribute) runs this, so each lane's
    message is emitted once and stays stable. Hoisting the gate above the env checks is
    behavior-equivalent for the single-env-var, controller-only, no-``-n`` invocation
    these lanes use (env-unset is a no-op either way).
    """
    for item in items:
        if _reads_the_clock(item):
            item.add_marker(pytest.mark.clock)
    config.stash[UNBOUND_ASYNC_TESTS] = sorted(
        item.nodeid
        for item in items
        if isinstance(item, pytest.Function)
        and inspect.iscoroutinefunction(item.obj)
        and "anyio_backend" not in item.fixturenames
    )
    if hasattr(config, "workerinput"):
        return
    for ln in NONSKIPPING_LANES:
        _enforce_nonskipping_lane(
            items,
            env_flag=ln.env_flag,
            import_target=ln.import_target,
            target_class=ln.target_class,
            lane=ln.lane,
            prerequisite=ln.prerequisite,
        )
