# One disposable scan supplies the preview verdict, hidden text, findings and risk together.
"""What Petasos would do with one input, without touching a live session.

The dashboard is a different process from the gateway. Each trial builds a
pipeline from the resolved settings. It does not write the enforcement spool,
and it does not download a model. Scanners for one settings shape are built
once and reused, so the first check can finish starting them.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import weakref
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from petasos.config.layers import resolve
from petasos.config.schema import ConfigError, to_mapping
from petasos.config.secrets import Secrets
from petasos.enforce.approvals import redact_display_text
from petasos.enforce.decisions import (
    Allow,
    Approve,
    Block,
    blocks,
    dangerous_tool_decision,
    guard_denial,
    is_dangerous,
    is_egress_sink,
    worst,
)
from petasos.enforce.messages import format_content_block, format_result_notice
from petasos.hermes.dashboard.catalog import combine
from petasos.hermes.dashboard.errors import ApiError, envelope
from petasos.hermes.dashboard.words import CHECK_NOTE, RISK_NOTE, RISK_TIERS, looks_for
from petasos.hermes.host import GUARDIAN_NAME, approval_grant, command_judge
from petasos.hermes.plugin import command_checker
from petasos.hermes.plugin import guardrail_surface as plugin_guardrail_surface
from petasos.model import Direction, PipelineResult, ScanFinding, Severity
from petasos.normalize import canonicalize_tool_name, normalize
from petasos.pipeline import Pipeline
from petasos.scanners.registry import (
    REGISTRY,
    BuildContext,
    Composition,
    ScannerSpec,
    ScannerStatus,
    compose,
)
from petasos.session.frequency import FrequencyTracker

if TYPE_CHECKING:
    from petasos.config.sections import PetasosConfig
    from petasos.guard.surface import GuardrailSurface

logger = logging.getLogger("petasos.hermes.dashboard")

MAX_CHARS = 20_000
COMPOSE_BUDGET_S = 2.0
SCAN_BUDGET_S = 2.0
# A timed-out awaiter cannot stop a model build. Retain its slot until done,
# and keep that work out of Hermes's shared executor.
_COMPOSE_SLOT = threading.Lock()
_COMPOSE_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="petasos-trial")
# Remembered scanners are shared. One trial on a loop scans them at a time.
_SCAN_TURNS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = (
    weakref.WeakKeyDictionary()
)


# Trial and live settings are requested together, and a person can return to
# a shape they already built. Four covers that without keeping every engine.
_KEPT_COMPOSITIONS = 4
_Built = tuple[Composition, bool]


class _CompositionMemory:
    """Remembered builds, held on an object so the module does not rebind them."""

    __slots__ = ("generation", "guard", "inflight", "inflight_key", "kept")

    def __init__(self) -> None:
        self.generation = 0
        self.guard = threading.Lock()
        self.inflight_key: tuple[object, ...] | None = None
        self.inflight: Future[_Built] | None = None
        self.kept: dict[tuple[object, ...], Composition] = {}


class _SlotClaim:
    """Who owns the compose slot while a waiter may be cancelled."""

    __slots__ = ("drop", "gate", "held")

    def __init__(self) -> None:
        self.gate = threading.Lock()
        self.held = False
        self.drop = False


# A second trial for the same settings shape waits for the build already running.
_MEMORY = _CompositionMemory()
_SESSION = "petasos-playground"
_DISPLAY_LIMIT = 500
# A tool's name in a message when the input was text, not a tool call.
_ANY_TOOL = "<tool>"

# What each decision means, in words. ``text`` is said of a tool call;
# ``text_in`` and ``text_out`` of text coming in or going out.
_OUTCOMES: dict[str, dict[str, str]] = {
    "block": {
        "label": "Blocked",
        "sentence": "The tool call would not run. The agent is told why.",
        "text_out": ("A tool call carrying this text would not run. The agent is told why."),
    },
    "approve": {
        "label": "Asks a person",
        "sentence": (
            "Hermes would ask a person before the tool call runs. It runs only if they say yes."
        ),
    },
    "flag": {
        "label": "Flagged",
        "sentence": (
            "The agent would get this text with a warning above it, and it counts toward "
            "the conversation's risk score. The text itself is not withheld."
        ),
    },
    "allow": {
        "label": "Allowed",
        "sentence": "Petasos would let this through unchanged.",
    },
    "none": {
        "label": "No decision",
        "sentence": "The check did not finish in time, so this preview has no decision.",
    },
}

CONFIDENCE_HELP = (
    "Match strength is how closely the text matched the rule, from 0 to 100%. "
    "It is not the chance that this is an attack."
)
_TIME_LIMIT = "Did not finish within Try it's time limit."
# A trial that cannot use the build already running does not pretend to be done.
_STILL_STARTING = "The checks are still starting. Press Check to run this again."
_STILL_STARTING_REASON = "The checks are still starting."
# Why an optional check took no part, in words. A check that is on but not
# working keeps the registry's own reason, which names the fault.
_PLAIN_REASON = {
    "not_installed": "Not installed. See this check on Overview.",
    "off": "Turned off in Settings.",
}

# A run that reported an error does not say which check it came from.
_RUN_ERROR = "A check reported an error in this run, so this page cannot say this one finished."

_Redactor = Callable[..., str]


class _TrialPipeline(Pipeline):
    # The tool guard consumes a result but returns only its decision and findings.
    # Keep the same scan's hidden text; never run the scanners a second time.
    result: PipelineResult | None = None

    def record_selfmod(self, session_id: str | None, finding: ScanFinding) -> None:
        # A preview is not an attempt to change the running agent.
        return None

    async def inspect(
        self,
        text: str,
        *,
        direction: Direction | None = None,
        session_id: str | None = None,
        weight_cap: float | None = None,
    ) -> PipelineResult:
        self.result = await super().inspect(
            text, direction=direction, session_id=session_id, weight_cap=weight_cap
        )
        return self.result


async def try_input(
    stored: Mapping[str, Any],
    *,
    text: str | None = None,
    direction: str | None = None,
    tool: str | None = None,
    arguments: Mapping[str, Any] | None = None,
    candidate: Mapping[str, Any] | None = None,
    registry: tuple[ScannerSpec, ...] | None = None,
    redactor: _Redactor | None = None,
    protected_paths: Callable[[], Iterable[str]] | None = None,
    guardrail_surface: Callable[[], GuardrailSurface] | None = None,
    time_budget: float = SCAN_BUDGET_S,
    max_chars: int = MAX_CHARS,
) -> dict[str, Any]:
    """The decision for one text or one tool call.

    Pass ``text`` or ``tool``, not both. ``candidate`` is a settings patch
    that is not saved. ``registry`` defaults to the real scanners. A scanner
    whose weights are not on disk does not take part and does not start a
    download. ``protected_paths`` defaults to an empty set. A tool trial's
    guardrail surface defaults to the plugin's surface for the resolved
    Hermes home; pass ``guardrail_surface`` to read a chosen home instead.
    """
    document = combine(stored, candidate or {})
    body = await _try(
        document,
        text=text,
        direction=direction,
        tool=tool,
        arguments=arguments,
        registry=registry,
        redactor=redactor,
        protected_paths=protected_paths,
        guardrail_surface=guardrail_surface,
        time_budget=time_budget,
        max_chars=max_chars,
    )
    return _mark(body, paused=document.get("enabled") is False)


# While protection is paused a trial still runs every check, but none of
# them checks the agent. Each check row says so, from one operating value.
PAUSED_NOTE = (
    "Protection is paused, so the agent's actions run unchecked. "
    "This shows what Petasos does once it is resumed."
)
_TRIAL_STATES = {
    "checked": "Checked",
    "skipped": "Skipped",
    "paused": "Paused",
    "unconfirmed": "Not confirmed",
}
_PAUSED_REASON = "Ran for this trial only. Paused for the agent."


def _mark(body: dict[str, Any], *, paused: bool) -> dict[str, Any]:
    """Name each check plain-first and give it one operating state for this trial."""
    specs = {spec.id: spec for spec in REGISTRY}
    for row in body.get("scanners", []):
        spec = specs.get(row.get("id"))
        purpose = spec.purpose if spec is not None else ""
        label = str(row.get("label") or "")
        row["name"] = f"{purpose} ({label})" if purpose and purpose != label else label
        if row.get("unconfirmed"):
            # The run reported an error it did not tie to one check; this state is kept as it is.
            code = "unconfirmed"
        elif row.get("participated") and paused:
            code = "paused"
            row["reason"] = _PAUSED_REASON
        elif row.get("participated"):
            code = "checked"
        else:
            code = "skipped"
        row["operating"] = {"code": code, "label": _TRIAL_STATES[code]}
    body["paused"] = paused
    body["paused_note"] = PAUSED_NOTE if paused else ""
    return body


def _scan_turn() -> asyncio.Lock:
    """The scan lock for the running loop. A lock cannot move to another loop."""
    loop = asyncio.get_running_loop()
    turn = _SCAN_TURNS.get(loop)
    if turn is None:
        turn = asyncio.Lock()
        _SCAN_TURNS[loop] = turn
    return turn


def _reset_shared_composition() -> None:
    """Forget remembered builds. Tests call this so one case does not leak into the next."""
    with _MEMORY.guard:
        _MEMORY.generation += 1
        _MEMORY.kept.clear()
        _MEMORY.inflight_key = None
        _MEMORY.inflight = None


def _composition_key(config: Any, specs: tuple[ScannerSpec, ...]) -> tuple[object, ...]:
    """Identity of the scanners a trial would build. Anonymization is applied later."""
    scanners = json.dumps(to_mapping(config.scanners), sort_keys=True, separators=(",", ":"))
    identity = tuple((spec.id, spec.build) for spec in specs)
    return (config.normalization.decode_payloads, scanners, identity)


def _saved_composition(key: tuple[object, ...]) -> Composition | None:
    with _MEMORY.guard:
        return _MEMORY.kept.get(key)


def _inflight_composition(key: tuple[object, ...]) -> Future[_Built] | None:
    with _MEMORY.guard:
        if _MEMORY.inflight_key == key:
            return _MEMORY.inflight
    return None


def _compose_for_trial(
    config: Any, context: BuildContext, specs: tuple[ScannerSpec, ...]
) -> _Built:
    """Build scanners, then load an engine a scan would otherwise load under its own budget.

    A warm-up that fails is still returned for this trial. It is not kept:
    the scanner may remember a load error that a later build could avoid.
    """
    composition = compose(config, context, registry=specs)
    # ``unavailable`` can be a load cooldown or a failed constructor. Both can
    # recover, so that composition is used once and not kept.
    reusable = not any(status.state == "unavailable" for status in composition.statuses)
    for scanner in composition.scanners:
        warm = getattr(scanner, "_ensure_loaded", None)
        if not callable(warm):
            continue
        try:
            warm()
        except Exception:
            reusable = False
            logger.debug(
                "playground could not warm %s", getattr(scanner, "name", "scanner"), exc_info=True
            )
    return composition, reusable


def _keep_composition(key: tuple[object, ...], composed: Composition) -> None:
    kept = _MEMORY.kept
    kept.pop(key, None)
    kept[key] = composed
    while len(kept) > _KEPT_COMPOSITIONS:
        del kept[next(iter(kept))]


def _remember_composition(done: Future[_Built], key: tuple[object, ...], generation: int) -> None:
    composed: Composition | None = None
    reusable = False
    if done.exception() is None:
        composed, reusable = done.result()
    with _MEMORY.guard:
        if _MEMORY.inflight is done:
            _MEMORY.inflight = None
            _MEMORY.inflight_key = None
        if composed is not None and reusable and _MEMORY.generation == generation:
            _keep_composition(key, composed)
    _COMPOSE_SLOT.release()


def _claim_slot(timeout: float, claim: _SlotClaim) -> bool:
    """Take the compose slot, or release it if the waiter was already cancelled."""
    got = _COMPOSE_SLOT.acquire(True, timeout)
    with claim.gate:
        if claim.drop:
            if got:
                _COMPOSE_SLOT.release()
            return False
        claim.held = got
    return got


def _abandon_claim(claim: _SlotClaim) -> None:
    """Drop a slot the cancelled waiter will not use, including one taken later."""
    with claim.gate:
        if claim.held:
            _COMPOSE_SLOT.release()
            claim.held = False
        else:
            claim.drop = True


async def _await_composition(worker: Future[_Built]) -> Composition:
    pending = asyncio.wrap_future(worker)
    # A cancelled waiter must not leave the worker's exception unretrieved.
    pending.add_done_callback(lambda done: None if done.cancelled() else done.exception())
    composed, _reusable = await asyncio.shield(pending)
    return composed


async def _shared_composition(config: Any, specs: tuple[ScannerSpec, ...]) -> Composition | None:
    """The scanners for this settings shape.

    A shape already built is returned at once. A shape being built is waited
    out, including past the steady-state budget, because that build is this
    check. A different shape that still holds the only worker is not waited
    out past ``COMPOSE_BUDGET_S``.
    """
    key = _composition_key(config, specs)
    saved = _saved_composition(key)
    if saved is not None:
        return saved
    inflight = _inflight_composition(key)
    if inflight is not None:
        return await _await_composition(inflight)
    claim = _SlotClaim()
    try:
        acquired = await asyncio.to_thread(_claim_slot, COMPOSE_BUDGET_S, claim)
    except BaseException:
        _abandon_claim(claim)
        raise
    if not acquired:
        saved = _saved_composition(key)
        if saved is not None:
            return saved
        inflight = _inflight_composition(key)
        if inflight is not None:
            return await _await_composition(inflight)
        logger.warning(
            "playground left a trial waiting: another composition still holds the worker "
            "after %ss",
            COMPOSE_BUDGET_S,
        )
        return None
    try:
        saved = _saved_composition(key)
        if saved is not None:
            return saved
        with _MEMORY.guard:
            generation = _MEMORY.generation
        worker = _COMPOSE_EXECUTOR.submit(_compose_for_trial, config, BuildContext(), specs)
        with _MEMORY.guard:
            _MEMORY.inflight = worker
            _MEMORY.inflight_key = key
        worker.add_done_callback(lambda done: _remember_composition(done, key, generation))
        with claim.gate:
            # The worker's callback releases the slot.
            claim.held = False
    finally:
        if claim.held:
            _COMPOSE_SLOT.release()
            claim.held = False
    return await _await_composition(worker)


def _not_started(
    resolved: Any, specs: tuple[ScannerSpec, ...], skipped: list[dict[str, Any]]
) -> dict[str, Any]:
    """Say the checks are still starting, without a basic-checks verdict."""
    seen = {str(row.get("id")) for row in skipped}
    rows: list[dict[str, Any]] = [
        {
            "id": "syntactic",
            "label": "Basic checks",
            "participated": False,
            "state": "unavailable",
            "reason": _STILL_STARTING_REASON,
            "link": None,
        }
    ]
    for spec in specs:
        if spec.id in seen:
            continue
        rows.append(
            {
                "id": spec.id,
                "label": spec.label,
                "participated": False,
                "state": "unavailable",
                "reason": _STILL_STARTING_REASON,
                "link": None,
            }
        )
        seen.add(spec.id)
    for row in skipped:
        if "link" not in row:
            row["link"] = _link(str(row.get("state") or ""), str(row.get("id") or ""))
    rows.extend(skipped)
    tracker = FrequencyTracker(resolved.config, secrets=Secrets())
    risk = _risk(resolved.config, tracker, True)
    risk["sentence"] = (
        "The checks are still starting, so this input's risk score is not available."
    )
    return envelope(
        decision="none",
        outcome={"code": "starting", "label": "Still starting", "sentence": _STILL_STARTING},
        confidence_help=CONFIDENCE_HELP,
        message="",
        findings=[],
        findings_omitted=0,
        normalized=None,
        normalized_changed=False,
        scanners=rows,
        timed_out=False,
        starting=True,
        checks_incomplete=False,
        check_note=CHECK_NOTE,
        anonymized=None,
        anonymization={
            "code": "unfinished",
            "sentence": "The checks are still starting, so there is no hidden-text preview yet.",
        },
        risk=risk,
    )


async def _try(
    document: Mapping[str, Any],
    *,
    text: str | None,
    direction: str | None,
    tool: str | None,
    arguments: Mapping[str, Any] | None,
    registry: tuple[ScannerSpec, ...] | None,
    redactor: _Redactor | None,
    protected_paths: Callable[[], Iterable[str]] | None,
    guardrail_surface: Callable[[], GuardrailSurface] | None,
    time_budget: float,
    max_chars: int,
) -> dict[str, Any]:
    if (text is None) == (tool is None):
        raise ApiError("invalid_input", "Send either a piece of text or a tool call.")
    if text is not None and not isinstance(text, str):
        raise ApiError("invalid_input", "Text must be a string.")
    if tool is not None and (not isinstance(tool, str) or not tool.strip()):
        raise ApiError("invalid_input", "A tool call needs a name.")
    if arguments is not None and not isinstance(arguments, Mapping):
        raise ApiError("invalid_input", "Tool arguments must be an object.")
    _bound_size(text, arguments, max_chars)
    try:
        resolved = resolve(document)
    except ConfigError as exc:
        first = exc.errors[0]
        raise ApiError("invalid_settings", first[1], path=first[0] or None) from exc
    specs, skipped = _registry(registry)
    paths = protected_paths if protected_paths is not None else (lambda: ())
    composition = await _shared_composition(resolved.config, specs)
    if composition is None:
        return _not_started(resolved, specs, skipped)
    async with _scan_turn():
        if text is not None:
            return await _text(
                resolved,
                composition.scanners,
                composition.statuses,
                skipped,
                text,
                direction,
                redactor,
                time_budget,
            )
        return await _tool(
            resolved,
            composition.scanners,
            composition.statuses,
            skipped,
            tool or "",
            arguments or {},
            redactor,
            paths,
            guardrail_surface,
            time_budget,
        )


def _bound_size(text: str | None, arguments: Mapping[str, Any] | None, max_chars: int) -> None:
    if text is not None and len(text) > max_chars:
        raise ApiError(
            "too_large",
            f"That text is longer than {max_chars} characters. Shorten it and try again.",
        )
    if arguments is not None:
        try:
            encoded = json.dumps(arguments)
        except (TypeError, ValueError) as exc:
            raise ApiError("invalid_input", "Tool arguments must be JSON.") from exc
        if len(encoded) > max_chars:
            raise ApiError(
                "too_large",
                f"Those arguments are longer than {max_chars} characters. "
                "Shorten them and try again.",
            )


def _registry(
    registry: tuple[ScannerSpec, ...] | None,
) -> tuple[tuple[ScannerSpec, ...], list[dict[str, Any]]]:
    chosen = REGISTRY if registry is None else registry
    if registry is not None:
        return chosen, []
    from petasos.scanners.prompt_guard import would_download

    if not would_download():
        return chosen, []
    kept = tuple(spec for spec in chosen if spec.id != "prompt_guard")
    skipped = [
        {
            "id": "prompt_guard",
            "label": "PromptGuard",
            "participated": False,
            "state": "unavailable",
            "reason": "Its model is not downloaded, and Try it does not download one.",
        }
    ]
    return kept, skipped


async def _text(
    resolved: Any,
    scanners: tuple[Any, ...],
    statuses: tuple[ScannerStatus, ...],
    skipped: list[dict[str, Any]],
    text: str,
    direction: str | None,
    redactor: _Redactor | None,
    time_budget: float,
) -> dict[str, Any]:
    way: Direction | None
    if direction is None:
        way = None
    elif direction == "inbound":
        way = "inbound"
    elif direction == "outbound":
        way = "outbound"
    else:
        raise ApiError("invalid_input", "Direction must be inbound or outbound.")
    pipeline = Pipeline(scanners, config=resolved.config, secrets=Secrets())
    timed_out = False
    try:
        result = await asyncio.wait_for(
            pipeline.inspect(text, direction=way),
            timeout=time_budget,
        )
    except TimeoutError:
        timed_out = True
        result = None
        logger.warning("playground text scan exceeded %ss", time_budget)
    findings = () if result is None else result.findings
    blocking = tuple(finding for finding in findings if blocks(finding.severity))
    if result is not None and "CancelledError" in result.errors:
        # The pipeline catches cancellation and returns it as an error. That is
        # the time limit firing, not a decision.
        timed_out = True
    # See docs/architecture/rationale.md, "Playground direction semantics".
    flagged = tuple(item for item in blocking if item.finding_type != "pii")
    unsafe = bool(blocking) or (result is not None and not result.safe)
    inbound = way != "outbound"
    if timed_out:
        decision = "allow"
        message = _OUTCOMES["none"]["sentence"]
    elif inbound and flagged:
        decision = "flag"
        top = worst(flagged)
        message = format_result_notice("findings", _ANY_TOOL, top, len(flagged))
    elif not inbound and unsafe:
        decision = "block"
        message = format_content_block("non_pii_param", _ANY_TOOL, blocking or findings)
    else:
        decision = "allow"
        message = ""
    body = _body(
        resolved,
        decision,
        message,
        findings,
        text,
        _scanner_rows(statuses, skipped, timed_out, result),
        timed_out,
        redactor,
        subject="text_out" if way == "outbound" else "text_in",
    )
    body["checks_incomplete"] = _errored(result)
    body.update(_hidden_text(resolved.config, result, statuses, timed_out, redactor))
    if decision == "allow" and body["anonymization"]["code"] == "hidden":
        body["outcome"]["sentence"] = (
            "Petasos would let this through with the selected personal information hidden."
        )
    # Score separately so a session overlay cannot change the text verdict.
    from petasos.guard.guard import ToolCallGuard

    tracker = FrequencyTracker(resolved.config, secrets=Secrets())
    risk_unavailable = False
    if not timed_out and resolved.config.frequency.enabled:
        try:
            # Weight cap only. This guard is not asked to recognise a tool call.
            guard = ToolCallGuard(pipeline, tracker, resolved.config, protected_paths=lambda: ())
            tracker.update(
                _SESSION, [f.rule_id for f in findings], weight_cap=guard.scan_weight_cap
            )
        except ValueError:
            # Guard-only validation must not discard an already completed text check.
            risk_unavailable = True
    body["risk"] = _risk(resolved.config, tracker, timed_out, unavailable=risk_unavailable)
    return body


async def _tool(
    resolved: Any,
    scanners: tuple[Any, ...],
    statuses: tuple[ScannerStatus, ...],
    skipped: list[dict[str, Any]],
    tool: str,
    arguments: Mapping[str, Any],
    redactor: _Redactor | None,
    protected_paths: Callable[[], Iterable[str]],
    guardrail_surface: Callable[[], GuardrailSurface] | None,
    time_budget: float,
) -> dict[str, Any]:
    from petasos.guard.guard import ToolCallGuard
    from petasos.guard.tools import READ_ONLY_TOOLS
    from petasos.session.taint import SessionTaintStore

    config = resolved.config
    secrets = Secrets()
    tracker = FrequencyTracker(config, secrets=secrets)
    pipeline = _TrialPipeline(
        scanners,
        config=config,
        secrets=secrets,
        frequency_tracker=tracker,
    )
    guard = ToolCallGuard(
        pipeline,
        tracker,
        config,
        secrets=secrets,
        protected_paths=protected_paths,
        guardrail_surface=(
            plugin_guardrail_surface if guardrail_surface is None else guardrail_surface
        ),
    )
    read_only = frozenset(
        canon for canon in (canonicalize_tool_name(name) for name in READ_ONLY_TOOLS) if canon
    )
    timed_out = False
    try:
        evaluated = await asyncio.wait_for(
            guard.evaluate(tool, dict(arguments), _SESSION),
            timeout=time_budget,
        )
    except TimeoutError:
        timed_out = True
        evaluated = None
        logger.warning("playground tool check exceeded %ss", time_budget)
    if pipeline.result is not None and "CancelledError" in pipeline.result.errors:
        timed_out = True
        evaluated = None
    findings: tuple[ScanFinding, ...] = ()
    deferred_to: str | None = None
    host_refuses = False
    decision = "allow"
    message = ""
    if timed_out:
        message = "The check did not finish in time, so this preview has no decision."
    elif evaluated is not None:
        findings = tuple(evaluated.findings)
        denied = guard_denial(tool, _SESSION, evaluated, logger=logger, emit=_discard)
        if isinstance(denied, Block):
            decision = "block"
            message = denied.message
        elif evaluated.guardrail_kind:
            if config.tools.self_change == "never":
                decision = "block"
                message = (
                    "The agent cannot change guardrails under these settings. "
                    "The operator makes those changes from outside the agent."
                )
            elif approval_grant().unattended:
                decision = "block"
                message = (
                    "Changing guardrails needs a person to approve it, "
                    "and nobody can be asked. The change would be refused."
                )
            else:
                decision = "approve"
                message = "A person must approve this guardrail change before it runs."
        elif not is_dangerous(tool, read_only):
            decision = "allow"
        else:
            sinks = _names(config.egress.sink_tools)
            namespaces = _names(config.egress.taint_namespaces)
            events: list[dict[str, object]] = []
            state = tracker.get_state(_SESSION)
            score = round(state.last_score, 1) if state is not None else 0.0
            chosen = dangerous_tool_decision(
                tool,
                dict(arguments),
                _SESSION,
                evaluated,
                is_egress_sink(tool, sinks),
                config.tools.dangerous_posture,
                True,
                approval_grant().unattended,
                namespaces=namespaces,
                taint_store=SessionTaintStore(config),
                always_approved=lambda _rule: False,
                degraded_recorded=lambda _session: False,
                excerpt_for=lambda: "",
                logger=logger,
                emit=lambda **fields: events.append(fields),
                command_judge=command_judge,
                score=score,
                tier=guard.session_tier(_SESSION),
                command_checker=command_checker,
                command_prompt_name="Hermes",
                command_guardian_name=GUARDIAN_NAME,
            )
            deferred = next(
                (event for event in events if event.get("event_type") == "deferred"), None
            )
            if isinstance(chosen, Block):
                decision = "block"
                message = chosen.message
            elif deferred is not None:
                decision = "allow"
                deferred_to = str(deferred["deferred_to"])
                host_refuses = deferred.get("host_refuses") is True
            elif isinstance(chosen, Approve):
                decision = "approve"
                message = chosen.message
            elif chosen is None or isinstance(chosen, Allow):
                decision = "allow"
    rendered = _argument_text(arguments)
    body = _body(
        resolved,
        decision,
        message,
        findings,
        rendered,
        _scanner_rows(statuses, skipped, timed_out, pipeline.result),
        timed_out,
        redactor,
    )
    body["checks_incomplete"] = timed_out or _errored(pipeline.result)
    if deferred_to is not None:
        body["outcome"] = {
            "code": "allow",
            "label": f"{deferred_to} will refuse" if host_refuses else f"Left for {deferred_to}",
            "sentence": (
                f"{deferred_to} will refuse this unread command."
                if host_refuses
                else f"Petasos would leave shell command checks to {deferred_to}. "
                "The command still has to pass those checks."
            ),
        }
    body.update(_hidden_text(config, pipeline.result, statuses, timed_out, redactor))
    body["risk"] = _risk(config, tracker, timed_out)
    return body


def _hidden_text(
    config: PetasosConfig,
    result: PipelineResult | None,
    statuses: tuple[ScannerStatus, ...],
    timed_out: bool,
    redactor: _Redactor | None,
) -> dict[str, Any]:
    content = None
    if not config.anonymization.enabled:
        code, sentence = "off", "Hiding personal information is off in these settings."
    elif result is None and not timed_out:
        code, sentence = "unchecked", "This input did not run the personal-information check."
    elif timed_out or result is None:
        code, sentence = (
            "unfinished",
            "The check did not finish, so there is no hidden-text preview.",
        )
    elif any(row.error for row in result.scanner_results if row.scanner_name == "presidio"):
        code, sentence = "unavailable", "The personal-information check could not run."
    elif not any(row.id == "presidio" and row.state == "active" for row in statuses) or not any(
        row.scanner_name == "presidio" for row in result.scanner_results
    ):
        state = next((row.state for row in statuses if row.id == "presidio"), "unavailable")
        code = "unavailable" if state == "active" else state
        sentence = {
            "off": "The personal-information check is turned off in these settings.",
            "not_installed": "The personal-information check is not installed.",
        }.get(state, "The personal-information check could not run.")
    elif result.sanitized_content is not None and not any(
        f.finding_type == "pii" and f.position is not None for f in result.findings
    ):
        code, sentence = "failed", "Petasos could not hide the personal information found."
    elif result.sanitized_content is not None:
        code, sentence = (
            "hidden",
            "Personal information selected by these settings is hidden below.",
        )
        content = _show(result.sanitized_content, redactor)
        if not content.strip():
            sentence = "No text remains in this preview."
    elif not any(f.finding_type == "pii" for f in result.findings):
        code, sentence = "none", "The personal-information check found no personal information."
    elif config.anonymization.entities and not result.errors:
        code, sentence = (
            "not_selected",
            "These settings do not hide the kinds of personal information found.",
        )
    else:
        code, sentence = "failed", "Petasos could not hide the personal information found."
    return {"anonymized": content, "anonymization": {"code": code, "sentence": sentence}}


def _risk(
    config: PetasosConfig, tracker: FrequencyTracker, timed_out: bool, *, unavailable: bool = False
) -> dict[str, Any]:
    from petasos.session.escalation import evaluate_tier

    thresholds = [
        {"label": RISK_TIERS[tier], "score": getattr(config.escalation, tier)}
        for tier in ("tier1", "tier2", "tier3")
    ]
    state = tracker.get_state(_SESSION)
    score = state.last_score if state is not None else 0.0
    label = RISK_TIERS[evaluate_tier(score, config)]
    tier: str | None = label
    if timed_out:
        sentence = "The check did not finish, so this input's risk score is not available."
        shown_score = None
        tier = None
    elif unavailable:
        sentence = "The risk score could not be calculated with these settings."
        shown_score = None
        tier = None
    elif not config.frequency.enabled:
        sentence = "Conversation risk scoring is off in these settings."
        shown_score = None
        tier = None
    else:
        shown_score = score
        sentence = f"This input alone scores {score:g}: {label.lower()}."
    limits = config.escalation
    threshold_sentence = (
        f"A conversation comes under closer watch at {limits.tier1:g}, has tool calls "
        f"blocked at {limits.tier2:g}, and is stopped at {limits.tier3:g}."
    )
    return {
        "score": shown_score,
        "tier": tier,
        "thresholds": thresholds,
        "sentence": sentence,
        "threshold_sentence": threshold_sentence,
        "note": RISK_NOTE,
    }


def _body(
    resolved: Any,
    decision: str,
    message: str,
    findings: tuple[ScanFinding, ...],
    source: str,
    scanners: list[dict[str, Any]],
    timed_out: bool,
    redactor: _Redactor | None,
    subject: str = "sentence",
) -> dict[str, Any]:
    flags = resolved.config.normalization
    normalised = normalize(
        source,
        nfkc=flags.nfkc,
        strip_zero_width=flags.zero_width,
        map_homoglyphs=flags.homoglyphs,
    ).normalized
    changed = normalised != source
    shown = _show(message, redactor)
    words = _OUTCOMES["none" if timed_out else decision]
    return envelope(
        decision=decision,
        outcome={
            "code": "none" if timed_out else decision,
            "label": words["label"],
            "sentence": words.get(subject, words["sentence"]),
        },
        confidence_help=CONFIDENCE_HELP,
        message=shown,
        findings=[_finding(item, resolved.config.rules) for item in findings[:50]],
        findings_omitted=max(0, len(findings) - 50),
        normalized=_show(normalised, redactor) if changed else None,
        normalized_changed=changed,
        scanners=scanners,
        timed_out=timed_out,
        check_note=CHECK_NOTE,
    )


def _can_turn_off(rules: Any, rule_id: str) -> bool:
    """Whether these settings would accept this rule in the list of rules turned off."""
    if rule_id in rules.suppress:
        return True
    try:
        replace(rules, suppress=(*rules.suppress, rule_id)).check()
    except ConfigError:
        return False
    return True


def _finding(finding: ScanFinding, rules: Any) -> dict[str, Any]:
    span = None
    if finding.position is not None:
        span = {"start": finding.position.start, "end": finding.position.end}
    if isinstance(finding.severity, Severity):
        severity = finding.severity.value
    else:
        severity = str(finding.severity)
    return {
        "rule": finding.rule_id,
        "severity": severity,
        "confidence": finding.confidence,
        "span": span,
        "sentence": looks_for(finding.rule_id, finding.message),
        "can_turn_off": _can_turn_off(rules, finding.rule_id),
    }


def _errored(result: PipelineResult | None) -> bool:
    """Whether a scan reported an error other than the time limit firing."""
    return result is not None and any(error != "CancelledError" for error in result.errors)


def _scanner_rows(
    statuses: tuple[ScannerStatus, ...],
    skipped: list[dict[str, Any]],
    timed_out: bool,
    result: PipelineResult | None,
) -> list[dict[str, Any]]:
    """Which checks took part in this run.

    Configuration says which checks could run; only the request's result
    says which did. An aggregate error cannot confirm optional checks finished.
    """
    completed = (
        {item.scanner_name for item in result.scanner_results if item.error is None}
        if result is not None and not timed_out
        else set()
    )
    basic_ran = "minimal" in completed
    errored = _errored(result)
    no_scan = "This run has no completed result for this check."
    rows: list[dict[str, Any]] = [
        {
            "id": "syntactic",
            "label": "Basic checks",
            "participated": basic_ran,
            "state": "active" if basic_ran else "unavailable",
            "reason": _TIME_LIMIT if timed_out else None if basic_ran else no_scan,
            "link": None,
        }
    ]
    for status in statuses:
        participated = status.state == "active" and status.id in completed
        state = "unavailable" if timed_out and status.state == "active" else status.state
        reason = _PLAIN_REASON.get(status.state, status.reason)
        if status.state == "active" and timed_out:
            reason = _TIME_LIMIT
        elif status.state == "active" and not participated:
            reason = no_scan
        row: dict[str, Any] = {
            "id": status.id,
            "label": status.label,
            "participated": participated,
            "state": state,
            "reason": reason,
            "link": _link(state, status.id),
        }
        if status.state == "active" and not timed_out and errored:
            row["participated"] = False
            row["unconfirmed"] = True
            row["reason"] = _RUN_ERROR
        rows.append(row)
    for row in skipped:
        if "link" not in row:
            row["link"] = _link(str(row.get("state") or ""), str(row.get("id") or ""))
    rows.extend(skipped)
    return rows


def _link(state: str, scanner_id: str) -> dict[str, str] | None:
    """Where a skipped check's reason points, when it points somewhere.

    A check that is not installed is explained on Overview. One that is turned
    off is that check's setting. Anything else has no route.
    """
    if state == "not_installed":
        return {"href": "#overview?panel=checks"}
    if state == "off" and scanner_id and scanner_id != "syntactic":
        return {"href": f"#settings?path=scanners.{scanner_id}.enabled"}
    return None


def _names(values: Iterable[str]) -> frozenset[str]:
    return frozenset(canon for canon in (canonicalize_tool_name(name) for name in values) if canon)


def _argument_text(arguments: Mapping[str, Any]) -> str:
    parts: list[str] = []
    for value in arguments.values():
        if isinstance(value, str):
            parts.append(value)
    return "\n".join(parts)


def _show(value: str, redactor: _Redactor | None) -> str:
    if not value:
        return ""
    shown, _status = redact_display_text(value, _DISPLAY_LIMIT, redact=redactor)
    return shown


def _discard(**_kwargs: object) -> None:
    return None
