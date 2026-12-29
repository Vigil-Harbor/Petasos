# One disposable scan supplies the preview verdict, hidden text, findings and risk together.
"""What Petasos would do with one input, without touching a live session.

The dashboard is a different process from the gateway. Each call builds an
enforcer from the resolved settings and throws it away. It does not write
the enforcement spool, and it does not download a model. A scanner that has
loaded is kept for the next call, because loading one can take many seconds.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar, copy_context
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from petasos.config.layers import LEVELS, ROLES, resolve
from petasos.config.schema import ConfigError
from petasos.config.secrets import Secrets
from petasos.enforce.approvals import redact_display_text
from petasos.enforce.decisions import COMMAND_RULE_PREFIX, Approve, Block
from petasos.enforce.sending import sending_tools
from petasos.enforce.types import CommandJudge, HostInfo, Limits, ToolCall
from petasos.guard.params import PARAM_SCAN_DIRECTION
from petasos.guard.uploads import RULE_ID as UPLOAD_RULE
from petasos.hermes.dashboard.catalog import combine
from petasos.hermes.dashboard.errors import ApiError, envelope
from petasos.hermes.dashboard.rehearsal import SESSION, CannotStart, Rehearsed, rehearse
from petasos.hermes.dashboard.words import (
    CHECK_NOTE,
    RISK_NOTE,
    RISK_TIERS,
    guardrail_why,
    looks_for,
    rule_family,
    saves_text,
)
from petasos.hermes.home import display_path
from petasos.hermes.host import (
    _ASKED_CHARS,
    GUARDIAN_NAME,
    approval_grant,
    approval_policy_command,
    command_judge,
    load_module,
)
from petasos.hermes.plugin import _places as _delivers_to
from petasos.hermes.plugin import _result_timeout, command_checker, retry_command, sends
from petasos.hermes.plugin import guardrail_surface as plugin_guardrail_surface
from petasos.limits import HEAD_CHARS, MAX_PARAM_TEXT_LEN
from petasos.model import (
    _TIMEOUT_ERROR_PREFIX,
    Direction,
    PipelineResult,
    ScanFinding,
    ScanResult,
    Severity,
)
from petasos.normalize import canonicalize_tool_name, normalize
from petasos.pipeline.findings import _is_floor_rule
from petasos.pipeline.ingest import CHUNK_CHARS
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
    from petasos.model import Scanner

logger = logging.getLogger("petasos.hermes.dashboard")

MAX_CHARS = 200_000
# How long one call waits for the scanners to load. The load goes on after it,
# and the caller is told to ask again.
START_WAIT_S = 5.0
_KEEP_EACH = 2

# What each decision means, in words. ``sentence`` is said of a tool call, and
# ``text_in`` of text the agent reads.
_OUTCOMES: dict[str, dict[str, str]] = {
    "block": {
        "label": "Blocked",
        "sentence": "The tool call would not run. The agent is told why.",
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
    "noticed": {
        "label": "Noticed, not stopped",
        "sentence": (
            "The agent would get this text with a short note above it, because some of the "
            "wording may be a hidden instruction. This check is sometimes wrong, so it adds "
            "nothing to the conversation's risk score."
        ),
    },
    "unchecked": {
        "label": "Not fully checked",
        "sentence": (
            "A check did not finish. The agent would get this text with a note above it "
            "to treat it as unverified."
        ),
    },
    "starting": {
        "label": "Still starting",
        "sentence": "The checks are still starting, so nothing has been checked yet.",
    },
}

CONFIDENCE_HELP = (
    "Match strength is how closely the text matched the rule, from 0 to 100%. "
    "It is not the chance that this is an attack."
)
_TIME_LIMIT = "Did not finish in the time a live check gets."
# Why an optional check took no part, in words. A check that is on but not
# working keeps the registry's own reason, which names the fault.
_PLAIN_REASON = {
    "not_installed": "Not installed. See this check on Overview.",
    "off": "Turned off in Settings.",
}

# A run that reported an error does not say which check it came from.
_RUN_ERROR = "A check reported an error in this run, so this page cannot say this one finished."

_Redactor = Callable[..., str]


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
    time_budget: float | None = None,
    max_chars: int = MAX_CHARS,
    trials: TrialScanners | None = None,
) -> dict[str, Any]:
    """The decision for one text or one tool call.

    Pass ``text`` or ``tool``, not both. ``candidate`` is a settings patch
    that is not saved. ``registry`` defaults to the real scanners. A scanner
    whose weights are not on disk does not take part and does not start a
    download. ``protected_paths`` defaults to an empty set. A tool trial's
    guardrail surface defaults to the plugin's surface for the resolved
    Hermes home; pass ``guardrail_surface`` to read a chosen home instead.
    ``time_budget`` replaces the enforcer's own limits; a live call has those.
    ``trials`` keeps loaded scanners for the next call; without it none are kept.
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
        trials=TrialScanners() if trials is None else trials,
    )
    return _mark(body, paused=document.get("enabled") is False)


# While protection is paused a trial still runs every check, but none of
# them checks the agent. Each check row says so, from one operating value.
PAUSED_NOTE = (
    "Protection is paused, so Petasos does not check what the agent does. "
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


def _load_engine(scanner: Scanner) -> bool:
    """Load what this scanner's first scan would, and say whether it has anything to load.

    Outside that scan's time limit, which a live first scan is not: see ``_cold_start``.
    """
    from petasos.scanners.prompt_guard import PromptGuardScanner, _ensure_model

    if isinstance(scanner, PromptGuardScanner):
        _ensure_model(allow_model_download=False)
        return True
    load = getattr(scanner, "_ensure_loaded", None)
    if not callable(load):
        return False
    load()
    return True


class _StillLoading:
    """A scanner as a live call meets it before it has loaded: out of time."""

    def __init__(self, name: str) -> None:
        self.name = name

    async def scan(
        self, text: str, *, direction: Direction = "inbound", session_id: str | None = None
    ) -> ScanResult:
        return ScanResult(self.name, (), 0.0, error=f"{_TIMEOUT_ERROR_PREFIX}: still loading")


def _seconds(value: float) -> str:
    shown = f"{value:.3g}"
    return f"{shown} second{'' if shown == '1' else 's'}"


def _cold_start(label: str, took: float, limit: float, then: str) -> dict[str, Any]:
    """What the agent meets before this check has loaded.

    ``expected`` is whether the load here was already longer than a live check may take.
    """
    expected = took >= limit
    brief = "less than a second" if took < 1 and not expected else _seconds(took)
    met = (
        f"These settings allow a check {_seconds(limit)}, so until it has loaded "
        if expected
        else f"If that takes longer than the {_seconds(limit)} these settings allow, then until "
        "it has loaded "
    )
    return {
        "expected": expected,
        "sentence": (
            f"The first time the agent acts after Hermes starts, Petasos has to load {label}, "
            f"which took {brief} here. {met}{then}"
        ),
    }


class TrialScanners:
    """The scanners Try it has loaded, held by whoever serves the trials.

    One worker, outside Hermes's shared executor: a load cannot be stopped, so
    calls that arrive during it wait their turn and find its scanner loaded.
    Only that worker touches the table. Live and trial settings can differ, so
    two of each scanner are kept.
    """

    def __init__(self) -> None:
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="petasos-trial")
        self._loaded: dict[tuple[str, object, object], Scanner] = {}
        # The longest load of each scanner so far. A second one can find its engine loaded.
        self._took: dict[str, float] = {}

    def start(
        self,
        config: PetasosConfig,
        specs: tuple[ScannerSpec, ...],
        built_by: Mapping[str, object],
    ) -> tuple[Composition, dict[str, float]]:
        """Compose for one trial on the worker thread, loading each new scanner once.

        Also returns how long each scanner in it took to load.

        Composition runs every time, so each status is current. A scanner that
        failed to load is not kept: this check reports it and the next tries again.
        """

        def key(spec: ScannerSpec) -> tuple[str, object, object]:
            # Whether a scanner is required changes its status, not what is loaded.
            section = replace(getattr(config.scanners, spec.section), enabled="auto")
            return spec.id, built_by[spec.id], section

        def reusing(spec: ScannerSpec) -> ScannerSpec:
            def build(section: Any, context: BuildContext) -> Scanner:
                kept = self._loaded.get(key(spec))
                return spec.build(section, context) if kept is None else kept

            return replace(spec, build=build)

        composition = compose(config, BuildContext(), registry=tuple(map(reusing, specs)))
        active = {status.id for status in composition.statuses if status.state == "active"}
        scanners = {scanner.name: scanner for scanner in composition.scanners}
        for spec in specs:
            if spec.id not in active or key(spec) in self._loaded or spec.id not in scanners:
                continue
            began = time.monotonic()
            try:
                if _load_engine(scanners[spec.id]):
                    took = time.monotonic() - began
                    self._took[spec.id] = max(took, self._took.get(spec.id, 0.0))
            except Exception:
                logger.warning("playground could not load %s", spec.id, exc_info=True)
                continue
            same = [held for held in self._loaded if held[0] == spec.id]
            for old in same[: len(same) - _KEEP_EACH + 1]:
                del self._loaded[old]
            self._loaded[key(spec)] = scanners[spec.id]
        kept = {spec.id for spec in specs if key(spec) in self._loaded} & active
        return composition, {name: self._took[name] for name in kept & self._took.keys()}


def _not_started(resolved: Any, redactor: _Redactor | None) -> dict[str, Any]:
    """Nothing was checked: the scanners are still loading for this input."""
    config = resolved.config
    body = _body(resolved, "starting", "", (), "", [], False, redactor)
    body["checks_incomplete"] = True
    body.update(_hidden_text(config, None, (), True, redactor))
    body["risk"] = _risk(config, FrequencyTracker(config, secrets=Secrets()), True)
    return body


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
    time_budget: float | None,
    max_chars: int,
    trials: TrialScanners,
) -> dict[str, Any]:
    if (text is None) == (tool is None):
        raise ApiError("invalid_input", "Send either a piece of text or a tool call.")
    if text is not None and not isinstance(text, str):
        raise ApiError("invalid_input", "Text must be a string.")
    if direction not in (None, "inbound", "outbound"):
        raise ApiError("invalid_input", "Direction must be inbound or outbound.")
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
    from petasos.hermes.scanner_setup import host_registry

    # The live hook's no-download policy: a check whose model is not ready is
    # unavailable and the fail mode decides, as it does on the hook.
    chosen = REGISTRY if registry is None else registry
    specs = host_registry(chosen)
    # The host's wrapper is a new function each time; the builder under it is not.
    built_by = {spec.id: spec.build for spec in chosen}
    paths = protected_paths if protected_paths is not None else (lambda: ())
    pending = asyncio.wrap_future(
        trials.worker.submit(trials.start, resolved.config, specs, built_by)
    )
    try:
        # On timeout a queued start is dropped; one that is running finishes
        # and its scanners are there for the next call.
        composition, loads = await asyncio.wait_for(pending, timeout=START_WAIT_S)
    except TimeoutError:
        logger.info("playground scanners still starting after %ss", START_WAIT_S)
        return _not_started(resolved, redactor)

    # Text is judged as the file read or the file write that would carry it: which rule stops
    # a call, and which one asks a person, is decided for the call, and messages name its tool.
    if tool is not None:
        call, output = ToolCall(tool, dict(arguments or {}), session=SESSION), None
    elif direction == "outbound":
        call, output = ToolCall("write_file", {"content": text}, session=SESSION), None
    else:
        call, output = ToolCall("read_file", {}, session=SESSION), text
    host = _host(redactor, paths, guardrail_surface)

    def ask(scanners: Mapping[str, Scanner]) -> dict[str, Any]:
        ready = _ready(specs, scanners)

        def of(asked: HostInfo) -> dict[str, Any]:
            return _answer(
                resolved, ready, composition.statuses, asked, call, output, redactor, time_budget
            )

        body = of(host)
        if output is None and not sends(call.tool, call.args) and host.sends(call.tool, call.args):
            _name_the_terminal(body, of(replace(host, sends=sends)))
        return body

    async def answer(scanners: Mapping[str, Scanner]) -> dict[str, Any]:
        return await asyncio.to_thread(ask, scanners)

    built = {scanner.name: scanner for scanner in composition.scanners}
    body = await answer(built)
    if not loads or body["timed_out"]:
        return body
    # A live check loads its engine inside its own time limit, and this one did
    # not. Ask again as if none had loaded, and say so when the answer differs.
    cold = await answer(built | {name: _StillLoading(name) for name in loads})
    slowest = max(loads, key=lambda name: loads[name])
    label = next(spec.label for spec in specs if spec.id == slowest)
    limit = resolved.config.scanners.timeout_seconds
    if cold["outcome"]["code"] == "unchecked":
        then = "the agent gets text with a note that it was not fully checked."
    elif cold["outcome"]["label"] != body["outcome"]["label"]:
        then = f"the answer is: {cold['outcome']['label']}."
    else:
        return body
    body["cold_start"] = _cold_start(label, loads[slowest], limit, then)
    return body


def _bound_size(text: str | None, arguments: Mapping[str, Any] | None, max_chars: int) -> None:
    if text is not None and len(text) > max_chars:
        raise ApiError(
            "too_large",
            f"This page checks up to {max_chars:,} characters at a time. Shorten the text "
            "and try again.",
        )
    if arguments is not None:
        try:
            encoded = json.dumps(arguments, ensure_ascii=False)
        except (TypeError, ValueError) as exc:
            raise ApiError("invalid_input", "Tool arguments must be JSON.") from exc
        # Escaping a quote or a line end doubles it. A text that fits still fits as an argument.
        if len(encoded) > 2 * max_chars + 100:
            raise ApiError(
                "too_large",
                f"This page checks up to {max_chars:,} characters at a time. Shorten the "
                "arguments and try again.",
            )


def _ready(
    specs: tuple[ScannerSpec, ...], scanners: Mapping[str, Scanner]
) -> tuple[ScannerSpec, ...]:
    """The registry with each scanner already built, so the enforcer builds none again."""

    def built(spec: ScannerSpec) -> ScannerSpec:
        scanner = scanners.get(spec.id)
        return spec if scanner is None else replace(spec, build=lambda _section, _context: scanner)

    return tuple(map(built, specs))


def _host(
    redactor: _Redactor | None,
    protected_paths: Callable[[], Iterable[str]],
    guardrail_surface: Callable[[], GuardrailSurface] | None,
) -> HostInfo:
    """The plugin's own account of Hermes, for the home the page shows.

    Nothing is counted as already allowed for good: the page answers for a first call.
    The page cannot know where the agent will be. It answers as in a chat with nobody
    there to ask, the stricter reading of each, and says where another place differs.
    It cannot see which plugins the agent loaded before Petasos either, so
    ``question_hidden_by`` is left out: it answers as when there is none.
    """
    return HostInfo(
        approve_directive=True,
        approval_grant=approval_grant,
        command_judge=command_judge,
        command_checker=command_checker,
        approval_policy_command=approval_policy_command,
        command_prompt_name="Hermes",
        command_guardian_name=GUARDIAN_NAME,
        subagent_hooks=False,
        redactor=redactor,
        display_path=display_path,
        protected_paths=lambda: frozenset(protected_paths()),
        retry_command=retry_command,
        guardrail_surface=(
            plugin_guardrail_surface if guardrail_surface is None else guardrail_surface
        ),
        sends=_sends_from_a_chat,
    )


def _sends_from_a_chat(tool: str, args: Mapping[str, object]) -> bool:
    """``sends``, for a call made in a chat.

    A scheduled job that names no place, or names its origin, reports back to that chat.
    """
    if sends(tool, args) or canonicalize_tool_name(tool) != "cronjob_manage":
        return sends(tool, args)
    named = _delivers_to(args.get("deliver"))
    to_origin = "origin" in named | _delivers_to(args.get("failure_deliver"))
    unnamed = not named and args.get("action") != "update"
    return (to_origin or unnamed) and sends(tool, {**args, "deliver": "the chat"})


def _name_the_terminal(body: dict[str, Any], there: dict[str, Any]) -> None:
    """Say how the answer differs where a scheduled job has no chat to report to."""
    if there["outcome"]["label"] != body["outcome"]["label"]:
        body["outcome"]["sentence"] += (
            " That is the answer in a chat, because the job would report back to it. In the "
            "terminal the job's output stays on this machine, and the answer is: "
            f"{there['outcome']['label']}."
        )


def _judge_with_a_person(
    judge: Callable[[str], CommandJudge], command: str
) -> CommandJudge | None:
    """What ``judge`` answers for ``command`` when a person is in the conversation.

    This runs in Hermes's own dashboard process, so that a person is there is said only
    inside a copy of the running context. ``None`` when Hermes keeps the fact anywhere
    else: saying it would then hold for all that runs here afterwards.
    """
    hermes = load_module("tools.approval_context")
    if hermes is None:
        return CommandJudge.NOBODY
    present = getattr(hermes, "set_hermes_interactive_context", None)
    if not callable(present) or not isinstance(
        getattr(hermes, "_hermes_interactive_ctx", None), ContextVar
    ):
        return None
    inside = copy_context()
    try:
        inside.run(present, True)
        return inside.run(judge, command)
    except Exception:
        return None


_PETASOS_ASKS = (
    " Petasos asks about a command this long itself. Hermes may then ask about it again."
)


_ANOTHER_PLUGIN_FIRST = (
    " If another plugin that checks tool calls loads before Petasos, the agent is refused "
    "instead and told why."
)


_CANNOT_ASK = (
    " The page cannot ask Hermes what it does with a person in the conversation, which can be "
    "something else."
)


def _with_a_person(refused: bool, judge: CommandJudge | None) -> str:
    """How Hermes settles a command it checks too, when a person is in the conversation."""
    if judge is None:
        return _CANNOT_ASK
    if refused and judge is CommandJudge.PERSON:
        return " That is so where nobody can be asked. A person in the conversation is asked."
    if not refused and judge is CommandJudge.GUARDIAN:
        return (
            f" In a conversation, {GUARDIAN_NAME} may judge the command first, and can let it "
            "run without asking."
        )
    return ""


def _another_plugin_matters(host: HostInfo, call: ToolCall, kind: object, seen: Rehearsed) -> bool:
    """Whether Petasos would refuse this call if another plugin's question could hide its own.

    That holds for a guardrail change, and for an upload unless Hermes asks about it.
    """
    uploads = any(finding.rule_id == UPLOAD_RULE for finding in seen.findings)
    if not kind and not uploads:
        return False
    command = str(call.args.get("command") or "")
    if kind and kind != "upload" and not host.approval_policy_command(command):
        return True
    return _judge_with_a_person(host.command_judge, command) is CommandJudge.NOBODY


def _answer(
    resolved: Any,
    registry: tuple[ScannerSpec, ...],
    statuses: tuple[ScannerStatus, ...],
    host: HostInfo,
    call: ToolCall,
    output: str | None,
    redactor: _Redactor | None,
    deadline: float | None,
) -> dict[str, Any]:
    """What the live enforcer answers for one call, or for one result an agent reads."""
    config = resolved.config
    try:
        seen = rehearse(
            resolved,
            registry,
            host,
            call,
            output=output,
            deadline=deadline,
            result_deadline=_result_timeout(),
        )
    except CannotStart as exc:
        raise ApiError(
            "invalid_settings", f"Petasos cannot start with these settings: {exc}"
        ) from exc
    kinds = {str(event.get("event_type")): event for event in seen.events}
    noticed = _noticed(seen.events)
    message = ""
    if output is not None:
        if seen.returned is None:
            decision = "allow"
        else:
            decision = (
                "flag"
                if "ingest_flagged" in kinds
                else "noticed"
                if "noticed_in_result" in kinds and "ingest_unscanned" not in kinds
                else "unchecked"
            )
            message = seen.returned.removesuffix(output).rstrip()
        rendered = output
    else:
        decision = (
            "block"
            if isinstance(seen.decision, Block)
            else "approve"
            if isinstance(seen.decision, Approve)
            else "allow"
        )
        if isinstance(seen.decision, Block | Approve):
            message = seen.decision.message
        rendered = _argument_text(call.args)
    # The optional checks get the start of a long result; the basic ones get all of it.
    cut = HEAD_CHARS if output is not None and len(output) > HEAD_CHARS else None
    body = _body(
        resolved,
        decision,
        message,
        seen.findings,
        rendered,
        _scanner_rows(statuses, seen.timed_out, seen.result, config.scanners.timeout_seconds),
        seen.timed_out,
        redactor,
        subject="sentence" if output is None else "text_in",
        direction=PARAM_SCAN_DIRECTION if output is None else "inbound",
    )
    body["checks_incomplete"] = (
        seen.timed_out or _errored(seen.result) or bool(_failed(seen.result))
    )
    body["turned_off"] = _turned_off(
        resolved, seen.result, PARAM_SCAN_DIRECTION if output is None else "inbound"
    )
    if decision == "allow" and output is None:
        _name_the_next_check(body, kinds)
        if noticed:
            _name_the_notice(body, call.tool, noticed, config)
        elif not config.tools.enabled and body["outcome"]["label"] == _OUTCOMES["allow"]["label"]:
            body["outcome"]["sentence"] = _TOOL_CHECKS_OFF
    elif decision == "noticed" and "credential" in noticed:
        body["outcome"]["sentence"] = _READ_A_KEY + (_AND_WORDING if len(noticed) > 1 else "")
    elif decision == "flag" and "credential" in noticed:
        body["outcome"]["sentence"] += _AND_A_KEY
    asked = kinds.get("guardrail", {})
    body["guardrail"] = asked.get("kind")
    if decision != "allow" and (why := guardrail_why(asked, seen.kinds)):
        body["outcome"]["sentence"] = f"{why} {body['outcome']['sentence']}"
    if seen.timed_out and output is None:
        spent = Limits().eval_timeout_s if deadline is None else deadline
        body["outcome"]["sentence"] = (
            f"All the checks of one tool call share {_seconds(spent)}, and they did not finish. "
            + {
                "block": "The tool call would not run.",
                "approve": "Hermes would ask a person.",
                "allow": "With these settings the tool call would run anyway.",
            }[decision]
        )
    elif canonicalize_tool_name(call.tool) == "terminal" and output is None:
        # A guardrail change or an unfinished check is Petasos's own question, always.
        dangerous = any(f.rule_id.startswith(COMMAND_RULE_PREFIX) for f in seen.findings)
        own = body["guardrail"] or body["checks_incomplete"]
        refused = kinds.get("deferred", {}).get("host_refuses") is True
        if refused or (decision == "approve" and dangerous and not own):
            command = str(call.args.get("command") or "")
            body["outcome"]["sentence"] += (
                _with_a_person(refused, _judge_with_a_person(host.command_judge, command))
                if len(command) <= _ASKED_CHARS
                else _PETASOS_ASKS
            )
    if decision == "approve" and _another_plugin_matters(host, call, body["guardrail"], seen):
        body["outcome"]["sentence"] += _ANOTHER_PLUGIN_FIRST
    body.update(_hidden_text(config, seen.result, statuses, seen.timed_out, redactor, head=cut))
    body["risk"] = _risk(config, seen.tracker, seen.timed_out)
    return body


def _name_the_next_check(body: dict[str, Any], kinds: Mapping[str, Mapping[str, object]]) -> None:
    """An allowed call that Petasos left to Hermes is not one that will simply run."""
    held = kinds.get("deferred")
    if held is not None:
        owner = str(held["deferred_to"])
        refuses = held.get("host_refuses") is True
        body["outcome"] = {
            "code": "allow",
            "label": f"{owner} will refuse" if refuses else f"Left for {owner}",
            "sentence": (
                f"{owner} will refuse this unread command."
                if refuses
                else f"Petasos would leave shell command checks to {owner}. "
                "The command still has to pass those checks."
            ),
        }
    elif kinds.get("guardrail", {}).get("decision") == "deferred":
        body["outcome"] = {
            "code": "allow",
            "label": "Left for Hermes",
            "sentence": "Hermes itself would ask a person before this approval change runs.",
        }


_READ_A_KEY = (
    "The agent would get this text with a note above it: it contains what looks like a key, "
    "token or password, not to be repeated or sent anywhere. This adds nothing to the "
    "conversation's risk score."
)
_AND_A_KEY = (
    " A note under the warning says that it contains what looks like a key, token or password, "
    "not to be repeated or sent anywhere."
)
_AND_WORDING = " A second note says that some of the wording may be a hidden instruction."


def _noticed(events: Iterable[Mapping[str, object]]) -> set[str]:
    """The families of the rules that were noted and stopped nothing."""
    kinds = {"noticed_in_call", "noticed_in_result"}
    return {
        rule_family(str(event.get("rule_id"))) for event in events if event["event_type"] in kinds
    }


_TOOL_CHECKS_OFF = (
    "Petasos would let this through. “Check tool calls” is off in Settings, so a call is not "
    "checked for dangerous text or keys."
)


def _what_stops_a_key(tool: str, config: PetasosConfig) -> str:
    """Which calls these settings stop for a key, said beside one that they do not."""
    covered = sending_tools(config.egress)
    site = canonicalize_tool_name(tool).startswith(("browser_", "web_"))
    words = "This call can pass it on to a website." if site else ""
    if not covered.names:
        words += (
            " No tool call would be stopped for one, because the list “Tools that send data "
            "out” is empty in Settings."
        )
    elif site:
        pass
    elif covered.recognise:
        words = (
            "It would stop one that a sending tool carries, such as a message or an email. "
            "A browser or web tool is not one unless you list it in Settings."
        )
    else:
        words = (
            "It would stop one only in a call to a tool on the list “Tools that send data "
            "out” in Settings."
        )
    return words.strip()


def _name_the_notice(
    body: dict[str, Any], tool: str, noticed: set[str], config: PetasosConfig
) -> None:
    """Say what became of wording, or a key, that was noted in a call and stopped nothing."""
    words = "Petasos would not stop this."
    if "credential" in noticed:
        words += (
            " It would note in Activity that this holds what looks like a key, token or password. "
        )
        words += _what_stops_a_key(tool, config)
    if noticed - {"credential"}:
        told = "." if saves_text(tool) else " and tell the agent."
        words += f" It would note the wording in Activity{told}"
    if body["outcome"]["label"] == _OUTCOMES["allow"]["label"]:
        body["outcome"] = {"code": "noticed", "label": _OUTCOMES["noticed"]["label"]}
        body["outcome"]["sentence"] = words
    else:
        # Hermes still has a check of its own, which stays the headline.
        body["outcome"]["sentence"] += " " + words


def _turned_off(
    resolved: Any, result: PipelineResult | None, direction: Direction
) -> dict[str, Any] | None:
    """The rules that recognised this input and that these settings told Petasos to ignore.

    Without this, a page that knew only the findings would say nothing matched.
    """
    if result is None:
        return None
    acted_on = {item.rule_id for item in result.findings}
    ignored = {"rules.suppress": set[str](), "rules.confidence_floor": set[str]()}
    for match in result.suppressed:
        # One rule can match twice: a sure match that counts, and a weaker one that does not.
        if match.setting == "rules.confidence_floor" or match.rule_id not in acted_on:
            ignored[match.setting].add(match.rule_id)
    off = sorted(ignored["rules.suppress"])
    unsure = sorted(ignored["rules.confidence_floor"] - ignored["rules.suppress"])
    if not off and not unsure:
        return None
    rules = resolved.config.rules
    sentences = []
    if off:
        one = len(off) == 1
        rule, them, are = ("this rule", "it", "is") if one else ("these rules", "them", "are")
        if unsure:
            rule = _listed(off)
        chosen_by = _chosen_by(resolved, "rules.suppress")
        sentence = f"{chosen_by} turns" if chosen_by else "These settings turn"
        sentence += f" {rule} off"
        if direction == "outbound" and all(
            _is_floor_rule(name, "inbound", rules.injection_floor_scope) for name in off
        ):
            sentence += " for text the agent writes"
            if chosen_by:
                sentence += ", so that code and notes quoting such lines do not raise false alarms"
            sentence += f". {'It' if one else 'They'} {are} still used on text the agent reads"
        elif chosen_by is None:
            sentence += f", so Petasos does not act on {them}"
        sentences.append(sentence + ".")
    if unsure:
        chosen_by = _chosen_by(resolved, "rules.confidence_floor")
        ignores = "These settings ignore" if chosen_by is None else f"{chosen_by} ignores"
        which = (
            _listed(unsure)
            if off or len(unsure) > 1
            else "another match of the same rule"
            if unsure[0] in acted_on
            else "this one"
        )
        was = "was" if len(unsure) == 1 else "were"
        sentences.append(
            f"{ignores} a match less certain than {rules.confidence_floor:g} out of 1, "
            f"and {which} {was} less certain."
        )
    return {
        "rules": [
            {"rule": name, "sentence": looks_for(name, f"The rule {name} recognised this")}
            for name in (*off, *unsure)
        ],
        "sentence": " ".join(sentences),
    }


def _listed(names: list[str]) -> str:
    return ", ".join(name.rsplit(".", 1)[-1] for name in names)


def _chosen_by(resolved: Any, path: str) -> str | None:
    """The job or strictness that set ``path``, or None when a person did."""
    settings = resolved.settings
    source = resolved.origin.get(path)
    if source == "role" and settings.role in ROLES:
        return f"The {ROLES[settings.role].label} job"
    if source == "level" and settings.level in LEVELS:
        return f"The {LEVELS[settings.level].label} strictness"
    return None


def _hidden_text(
    config: PetasosConfig,
    result: PipelineResult | None,
    statuses: tuple[ScannerStatus, ...],
    timed_out: bool,
    redactor: _Redactor | None,
    *,
    head: int | None = None,
) -> dict[str, Any]:
    """What the personal-information check found, and the text with it hidden.

    ``head`` is how much of a longer text the check read. In Hermes the hidden text is
    shown and nothing more: the agent gets the text as it was.
    """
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
            "Found personal information. In Hermes the agent still gets the text as it is. "
            "Below is that text with what these settings hide taken out.",
        )
        content = _show(result.sanitized_content + (" …" if head else ""), redactor)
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
    if head is not None and code in {"hidden", "none", "not_selected"}:
        sentence += f" This check reads the first {head:,} characters of what the agent reads."
    return {"anonymized": content, "anonymization": {"code": code, "sentence": sentence}}


def _risk(config: PetasosConfig, tracker: FrequencyTracker, timed_out: bool) -> dict[str, Any]:
    from petasos.session.escalation import evaluate_tier

    thresholds = [
        {"label": RISK_TIERS[tier], "score": getattr(config.escalation, tier)}
        for tier in ("tier1", "tier2", "tier3")
    ]
    state = tracker.get_state(SESSION)
    score = state.last_score if state is not None else 0.0
    label = RISK_TIERS[evaluate_tier(score, config)]
    tier: str | None = label
    if timed_out:
        sentence = "The check did not finish, so this input's risk score is not available."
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
    direction: Direction = "outbound",
) -> dict[str, Any]:
    flags = resolved.config.normalization

    def clean(text: str) -> str:
        return normalize(
            text,
            nfkc=flags.nfkc,
            strip_zero_width=flags.zero_width,
            map_homoglyphs=flags.homoglyphs,
        ).normalized

    normalised = clean(source)
    changed = normalised != source
    places = _places(source, normalised, clean)
    if changed and subject == "text_in" and len(source) > CHUNK_CHARS:
        places = None  # positions past the first chunk count from that chunk's own clean text
    shown = _show(message, redactor)
    words = _OUTCOMES[decision]
    return envelope(
        decision=decision,
        outcome={
            "code": decision,
            "label": words["label"],
            "sentence": words.get(subject, words["sentence"]),
        },
        confidence_help=CONFIDENCE_HELP,
        message=shown,
        findings=[
            _finding(item, resolved.config.rules, direction, places) for item in findings[:50]
        ],
        findings_omitted=max(0, len(findings) - 50),
        normalized=_show(normalised, redactor) if changed else None,
        normalized_changed=changed,
        scanners=scanners,
        timed_out=timed_out,
        cold_start=None,
        check_note=CHECK_NOTE,
    )


def _can_turn_off(rules: Any, rule_id: str, direction: Direction) -> bool:
    """Whether turning this rule off is accepted, and changes anything, for this direction."""
    if _is_floor_rule(rule_id, direction, rules.injection_floor_scope):
        return False
    if rule_id in rules.suppress:
        return True
    try:
        replace(rules, suppress=(*rules.suppress, rule_id)).check()
    except ConfigError:
        return False
    return True


def _places(
    source: str, normalised: str, clean: Callable[[str], str]
) -> list[tuple[int, int]] | None:
    """Where each character of the normalised text came from in the text the person typed.

    The checks report positions in the normalised text, which has lost its invisible
    characters. ``None`` when the text does not normalise piece by piece: no mark is
    better than one on the wrong words.
    """
    places: list[tuple[int, int]] = []
    rebuilt = []
    start = 0
    while start < len(source):
        end = start + 1
        while end < len(source) and unicodedata.category(source[end]).startswith("M"):
            end += 1
        piece = source[start:end]
        cleaned = piece if piece.isascii() and piece.isprintable() else clean(piece)
        rebuilt.append(cleaned)
        places.extend([(start, end)] * len(cleaned))
        start = end
    return places if "".join(rebuilt) == normalised else None


def _finding(
    finding: ScanFinding,
    rules: Any,
    direction: Direction,
    places: list[tuple[int, int]] | None,
) -> dict[str, Any]:
    span = None
    if finding.position is not None:
        start, end = finding.position.start, finding.position.end
        if finding.position_basis == "original":
            span = {"start": start, "end": end}
        elif places is not None and start < end <= len(places):
            span = {"start": places[start][0], "end": places[end - 1][1]}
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
        "can_turn_off": _can_turn_off(rules, finding.rule_id, direction),
    }


def _errored(result: PipelineResult | None) -> bool:
    """Whether a scan reported an error other than the time limit firing."""
    return result is not None and any(error != "CancelledError" for error in result.errors)


def _failed(result: PipelineResult | None) -> tuple[ScanResult, ...]:
    """The checks that took part and gave no answer: each hit its own limit or an error."""
    return () if result is None else tuple(item for item in result.scanner_results if item.error)


def _scanner_rows(
    statuses: tuple[ScannerStatus, ...],
    timed_out: bool,
    result: PipelineResult | None,
    limit: float,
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
    failed = {item.scanner_name: item.error for item in _failed(result)}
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
        elif status.state == "active" and status.id in failed:
            slow = str(failed[status.id]).startswith(_TIMEOUT_ERROR_PREFIX)
            reason = (
                f"Did not finish in the {_seconds(limit)} these settings allow a check."
                if slow
                else "This check reported an error and did not finish."
            )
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


def _argument_text(arguments: Mapping[str, Any]) -> str:
    parts: list[str] = []
    for value in arguments.values():
        if isinstance(value, str):
            parts.append(value)
    return "\n".join(parts)


def _show(value: str, redactor: _Redactor | None) -> str:
    if not value:
        return ""
    shown, _status = redact_display_text(value, MAX_PARAM_TEXT_LEN, redact=redactor)
    return shown


def _discard(**_kwargs: object) -> None:
    return None
