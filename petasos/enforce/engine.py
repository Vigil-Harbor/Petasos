"""Build the pipeline an enforcer runs, and apply a later settings snapshot.

Scanner construction goes through the registry. A live change updates the
pipeline, the guard, lineage, and the egress sets. A restart-only change is
left as it is and reported. Secrets are not settings: a new secret is logged
and the one already in use stays.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from petasos.config.schema import apply_live
from petasos.config.secrets import require_hash_key
from petasos.config.sections import PetasosConfig
from petasos.enforce.sending import SendingTools, canonical_names, sending_tools
from petasos.guard.guard import ToolCallGuard
from petasos.pipeline import Pipeline
from petasos.scanners.registry import REGISTRY, BuildContext, ScannerSpec, compose
from petasos.session.frequency import FrequencyTracker
from petasos.session.lineage import LineageRegistry
from petasos.session.taint import SessionTaintStore

if TYPE_CHECKING:
    import logging
    from collections.abc import Callable, Mapping, Sequence

    from petasos.config.schema import ReconfigureResult
    from petasos.config.secrets import Secrets
    from petasos.enforce.stops import KeptStops
    from petasos.enforce.types import Clock, HostInfo
    from petasos.guard.guardrail import CheckFailures
    from petasos.model import Scanner

_SEMGREP_PREFIX = "scanners.semgrep."
_SECRET_UNSET = "PETASOS_SESSION_SECRET not set - HMAC session binding disabled"
_SECRET_BAD = "PETASOS_SESSION_SECRET is not valid base64 - HMAC session binding disabled"
_HASH_MISSING = (
    "PETASOS_HASH_KEY not set but redaction_mode=hash "
    "- PII anonymization will fail. Set PETASOS_HASH_KEY "
    "or change redaction_mode."
)
_SECRET_KEPT = (
    "reconfigure: session_secret change ignored (restart required); the live secret is preserved"
)
_SEMGREP_KEPT = "Semgrep settings change ignored: restart required"


def syntactic_scanner() -> Scanner:
    """The syntactic scanner, built by ``compose`` with no optional backends.

    The cold-start gate uses this until the pipeline exists. Construction stays
    inside the registry.
    """
    composed = compose(PetasosConfig(), BuildContext(), registry=())
    return composed.scanners[0]


@dataclass
class Engine:
    """The live pipeline and the state that sits beside it."""

    pipeline: Pipeline
    guard: ToolCallGuard
    tracker: FrequencyTracker
    lineage: LineageRegistry | None
    taint: SessionTaintStore
    egress: SendingTools
    namespaces: frozenset[str]
    config: PetasosConfig
    secrets: Secrets
    semgrep_warned: bool = False

    def fail_mode(self) -> str:
        """The live fail mode. An unexpected value is treated as degraded."""
        mode = self.config.fail_mode
        if mode in ("open", "degraded", "closed"):
            return mode
        return "degraded"


def link_helper(
    engine: Engine, child: str, parent: str | None, stops: KeptStops | None = None
) -> None:
    """Link ``child`` to ``parent``, or end its link when there is no parent."""
    if engine.lineage is None:
        return
    if parent is None:
        engine.lineage.unregister(child)
        engine.tracker.helper_finished(child)
        return
    # In this order, a parent stopped at the same moment is seen by one of the two.
    engine.lineage.register(child, parent)
    with engine.tracker._lock:
        # The conversation a kept stop names. The host may know the parent by one of its
        # sessions, and a stop of that name would be a second one that no lift reaches.
        kept = stops.find(parent) if stops is not None else None
        # Restore an evicted parent until the child has inherited its stop.
        if kept is not None:
            engine.tracker.stop(kept)
        engine.tracker.helper_started(child, kept or parent)


def _audit(logger: logging.Logger) -> Callable[..., None]:
    def handle(event: object) -> None:
        session_id = getattr(event, "session_id", "")
        sequence = getattr(event, "sequence_number", "")
        event_type = getattr(event, "event_type", "")
        logger.info(
            "PETASOS_AUDIT session=%s seq=%s type=%s",
            session_id,
            sequence,
            event_type,
        )
        payload = getattr(event, "payload", None)
        read = getattr(payload, "get", None)
        if not callable(read):
            return
        if not read("emit_findings"):
            return
        findings = read("findings", ())
        if not isinstance(findings, tuple | list):
            return
        for finding in findings:
            read_finding = getattr(finding, "get", None)
            if not callable(read_finding):
                continue
            logger.info(
                "PETASOS_AUDIT_FINDING session=%s seq=%s rule_id=%s "
                "severity=%s confidence=%s direction=%s",
                session_id,
                sequence,
                read_finding("rule_id"),
                read_finding("severity"),
                read_finding("confidence"),
                read_finding("direction"),
            )

    return handle


def _alert(logger: logging.Logger) -> Callable[..., None]:
    def handle(alert: object) -> None:
        logger.warning(
            "PETASOS_ALERT rule=%s tier=%s session=%s: %s",
            getattr(alert, "rule_id", ""),
            getattr(alert, "tier", "n/a"),
            getattr(alert, "session_id", ""),
            getattr(alert, "message", ""),
        )

    return handle


def _boot_warnings(config: PetasosConfig, secrets: Secrets, logger: logging.Logger) -> None:
    if secrets.session_secret is None:
        logger.warning(_SECRET_UNSET)
    if config.anonymization.mode == "hash" and not secrets.hash_key:
        logger.warning(_HASH_MISSING)


def build_engine(
    config: PetasosConfig,
    secrets: Secrets,
    *,
    host: HostInfo,
    clock: Clock,
    scanners: Sequence[Scanner],
    registry: tuple[ScannerSpec, ...],
    logger: logging.Logger,
    secret_invalid: bool,
    origin: Mapping[str, str] | None = None,
    check_failures: CheckFailures | None = None,
    on_stop: Callable[[str], None] | None = None,
) -> Engine:
    """Compose scanners and construct the pipeline, guard, and stores.

    Scores, lineage and alert windows are timed by ``clock``.
    ``secret_invalid`` selects the base64 warning. A missing secret uses the
    unset warning. Both are boot-only.
    """
    if secret_invalid:
        logger.warning(_SECRET_BAD)
    else:
        _boot_warnings(config, secrets, logger)
    composition = compose(config, BuildContext(), registry=registry)
    chosen: list[Scanner] = list(composition.scanners)
    present = {scanner.name for scanner in chosen}
    for extra in scanners:
        if extra.name in present:
            continue
        chosen.append(extra)
        present.add(extra.name)
    lineage: LineageRegistry | None
    if host.subagent_hooks:
        registry_live = LineageRegistry(config, monotonic=clock.monotonic)
        lineage = registry_live
        tracker = FrequencyTracker(
            config,
            secrets=secrets,
            is_pinned=registry_live.is_pinned,
            on_terminate=registry_live.let_go,
            on_stop=on_stop,
            helpers_of=registry_live.descendants,
            monotonic=clock.monotonic,
        )
        logger.info("Petasos sub-agent lineage active")
    else:
        lineage = None
        tracker = FrequencyTracker(
            config, secrets=secrets, on_stop=on_stop, monotonic=clock.monotonic
        )
        logger.info("Petasos sub-agent lineage inactive (sub-agent hooks unavailable)")
    pipeline = Pipeline(
        chosen,
        config=config,
        secrets=secrets,
        host_id=host.host_id,
        on_audit=_audit(logger),
        on_alert=_alert(logger),
        frequency_tracker=tracker,
    )
    guard = ToolCallGuard(
        pipeline,
        tracker,
        config,
        secrets=secrets,
        origin=origin,
        lineage=lineage,
        protected_paths=host.protected_paths,
        guardrail_surface=host.guardrail_surface,
        check_failures=check_failures,
    )
    egress = sending_tools(config.egress, host.sends)
    namespaces = canonical_names(config.egress.taint_namespaces)
    if not egress.names:
        logger.warning(
            "egress_sink_tools is empty (or all names canonicalized away). "
            "PII will not be blocked on any egress tool"
        )
    if config.egress.taint_namespaces and not namespaces:
        logger.warning(
            "source_taint_namespaces is set but all names canonicalized away. "
            "The source-taint egress fence will match no producing tool"
        )
    names = [scanner.name for scanner in chosen]
    unavailable = [status.id for status in composition.statuses if status.state == "unavailable"]
    logger.info(
        "Petasos initialized: scanners=%s, unavailable=%s, fail_mode=%s, host_id=%s",
        names,
        unavailable,
        config.fail_mode,
        host.host_id,
    )
    return Engine(
        pipeline=pipeline,
        guard=guard,
        tracker=tracker,
        lineage=lineage,
        taint=SessionTaintStore(config),
        egress=egress,
        namespaces=namespaces,
        config=pipeline.config,
        secrets=secrets,
    )


def validate_snapshot(engine: Engine, proposed: PetasosConfig) -> None:
    """Check a candidate without mutating any live enforcement state."""
    live, _result = apply_live(engine.config, proposed)
    engine.guard.validate_config(live)
    require_hash_key(live, engine.secrets)
    # Use the tracker's own parser without touching live sessions or tombstones.
    staged_tracker = FrequencyTracker(engine.config, secrets=engine.secrets)
    staged_tracker.apply_config(live)


def apply_snapshot(
    engine: Engine,
    proposed: PetasosConfig,
    secrets: Secrets,
    logger: logging.Logger,
    *,
    origin: Mapping[str, str] | None = None,
) -> ReconfigureResult:
    """Apply one snapshot. Restart fields and secrets stay as they are.

    Validate the restart-preserving tree before mutation. The caller serialises
    this transaction with pipeline inspection.
    """
    validate_snapshot(engine, proposed)
    live, result = apply_live(engine.config, proposed)
    egress = sending_tools(live.egress, engine.egress.host_sends)
    namespaces = canonical_names(live.egress.taint_namespaces)

    # Reconfigure mostly replaces cached fields. Retain those fields, plus the
    # tombstones it trims in place, so even a failure after validation can
    # restore the exact state (including alert buffers and guard tripwires).
    # The caller holds the inspect lock; the tracker lock also protects against
    # concurrent session bookkeeping while its tombstone cap changes.
    with engine.tracker._lock:
        owners: list[object] = [
            engine.pipeline,
            engine.pipeline._audit_emitter,
            engine.pipeline._alert_manager,
            engine.guard,
            engine.guard._spawn_budget,
            engine.tracker,
            engine.taint,
        ]
        if engine.pipeline._minimal_scanner is not None:
            owners.append(engine.pipeline._minimal_scanner)
        if engine.lineage is not None:
            owners.append(engine.lineage)
        saved = [(owner, vars(owner).copy()) for owner in owners]
        tombstones = engine.tracker._terminated_ids.copy()
        try:
            engine.pipeline.reconfigure(proposed)
            engine.guard.apply_config(live, origin=origin)
            if engine.lineage is not None:
                engine.lineage.apply_config(live)
            engine.taint.apply_config(live)
            engine.guard.forget_protected_paths()
        except Exception:
            for owner, state in saved:
                vars(owner).update(state)
            engine.tracker._terminated_ids.clear()
            engine.tracker._terminated_ids.update(tombstones)
            raise
    engine.egress = egress
    engine.namespaces = namespaces
    engine.config = live
    semgrep = [path for path in result.restart_required if path.startswith(_SEMGREP_PREFIX)]
    others = [path for path in result.restart_required if not path.startswith(_SEMGREP_PREFIX)]
    if semgrep and not engine.semgrep_warned:
        engine.semgrep_warned = True
        logger.warning(_SEMGREP_KEPT)
    if secrets.session_secret != engine.secrets.session_secret:
        logger.warning(_SECRET_KEPT)
    if others:
        logger.warning("restart required: %s", ", ".join(others))
    return result


DEFAULT_REGISTRY = REGISTRY
