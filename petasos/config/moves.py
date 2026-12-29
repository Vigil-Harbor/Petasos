"""Where each setting of the flat 0.5 configuration went.

Migration converts a stored section with this table. A rejected setting name
is looked up here too, so the error can say what the name is called now.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, Literal, NoReturn

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

_Kind = Literal["leaf", "role", "arm", "scanners", "drop"]


@dataclass(frozen=True, slots=True)
class FieldMove:
    """Describe how a 0.5 field maps into settings or a dropped-field note.

    ``path`` is the new leaf, ``role``, or ``enabled``. It is None when the
    name is dropped. ``kind`` says which of those a caller is looking at.
    ``note`` is the sentence used when the name is dropped."""

    old: str
    path: str | None
    kind: _Kind = "leaf"
    note: str = ""


class Removed:
    """A method or property that 0.5 had: reading it says what to use instead.

    It raises ``AttributeError``, so ``hasattr`` is false.
    """

    def __init__(self, advice: str) -> None:
        self._advice = advice

    def __set_name__(self, owner: type[object], name: str) -> None:
        self._name = name

    def __get__(self, instance: object, owner: type[object]) -> NoReturn:
        raise AttributeError(
            f"{owner.__name__}.{self._name} was removed. {self._advice}", name=self._name
        )


def _where_secret(argument: str) -> str:
    # 0.5 decoded a stored session secret itself.
    value = "base64.b64decode(...)" if argument == "session_secret" else "..."
    return (
        f"Under Hermes, set PETASOS_{argument.upper()} in Hermes's settings form for Petasos. "
        f"In the library, pass petasos.Secrets({argument}={value}) as secrets."
    )


def _move(
    old: str,
    path: str | None,
    kind: _Kind = "leaf",
    note: str = "",
) -> FieldMove:
    return FieldMove(old=old, path=path, kind=kind, note=note)


MOVES: tuple[FieldMove, ...] = (
    _move("normalize_nfkc", "normalization.nfkc"),
    _move("strip_zero_width", "normalization.zero_width"),
    _move("map_homoglyphs", "normalization.homoglyphs"),
    _move("decode_encoded_payloads", "normalization.decode_payloads"),
    _move("direction", "direction"),
    _move("fail_mode", "fail_mode"),
    _move("scanner_timeout_seconds", "scanners.timeout_seconds"),
    _move("scanner_circuit_breaker_threshold", "scanners.breaker_threshold"),
    _move("scanner_circuit_breaker_cooldown_seconds", "scanners.breaker_cooldown_seconds"),
    _move("init_wait_timeout_seconds", "startup.wait_seconds"),
    _move("anonymize", "anonymization.enabled"),
    _move("pii_entities", "anonymization.entities"),
    _move("presidio_entities", "scanners.presidio.entities"),
    _move("presidio_entities_extra", "scanners.presidio.entities_extra"),
    _move("presidio_score_threshold", "scanners.presidio.score_threshold"),
    _move("redaction_mode", "anonymization.mode"),
    _move("frequency_enabled", "frequency.enabled"),
    _move("escalation_enabled", "escalation.enabled"),
    _move("tool_guard_enabled", "tools.enabled"),
    _move("audit_enabled", "audit.enabled"),
    _move("alert_enabled", "alerting.enabled"),
    _move("alert_cooldown_seconds", "alerting.cooldown_seconds"),
    _move("alert_per_minute_cap", "alerting.per_minute_cap"),
    _move("alert_per_hour_cap", "alerting.per_hour_cap"),
    _move("alert_critical_per_minute_cap", "alerting.critical_per_minute_cap"),
    _move("alert_high_severity_threshold", "alerting.high_severity_threshold"),
    _move("alert_rapid_fire_count", "alerting.rapid_fire_count"),
    _move("alert_rapid_fire_window_seconds", "alerting.rapid_fire_window_seconds"),
    _move("alert_cross_session_burst_count", "alerting.cross_session_burst_count"),
    _move(
        "alert_cross_session_burst_window_seconds", "alerting.cross_session_burst_window_seconds"
    ),
    _move("alert_pii_volume_threshold", "alerting.pii_volume_threshold"),
    _move("alert_pii_volume_window_seconds", "alerting.pii_volume_window_seconds"),
    _move("alert_ring_buffer_capacity", "alerting.ring_buffer_capacity"),
    _move("alert_per_session_contribution_cap", "alerting.per_session_contribution_cap"),
    _move("alert_max_session_contribution_entries", "alerting.max_session_contribution_entries"),
    _move("audit_verbosity", "audit.verbosity"),
    _move("audit_emit_findings", "audit.emit_findings"),
    _move("frequency_half_life_seconds", "frequency.half_life_seconds"),
    _move("frequency_weights", "frequency.weights"),
    _move("rolling_window_seconds", "frequency.rolling_window_seconds"),
    _move("rolling_threshold", "frequency.rolling_threshold"),
    _move("tier1_threshold", "escalation.tier1"),
    _move("tier2_threshold", "escalation.tier2"),
    _move("tier3_threshold", "escalation.tier3"),
    _move("max_sessions", "sessions.max"),
    _move("session_ttl_seconds", "sessions.ttl_seconds"),
    _move("max_new_sessions_per_minute", "sessions.max_new_per_minute"),
    _move("max_terminated_tombstones", "sessions.max_tombstones"),
    _move("subagent_lineage_enabled", "tools.lineage.enabled"),
    _move("delegate_fanout_enabled", "tools.fanout.enabled"),
    _move("lineage_max_depth", "tools.lineage.max_depth"),
    _move("lineage_max_edges", "tools.lineage.max_edges"),
    _move("lineage_edge_ttl_seconds", "tools.lineage.edge_ttl_seconds"),
    _move("delegate_max_fanout_per_window", "tools.fanout.max_per_window"),
    _move("delegate_fanout_window_seconds", "tools.fanout.window_seconds"),
    _move("delegate_tool_names", "tools.delegate_names"),
    _move("egress_sink_tools", "egress.sink_tools"),
    _move("source_taint_namespaces", "egress.taint_namespaces"),
    _move("taint_min_span_length", "egress.taint_min_span_length"),
    _move("semgrep_engine_path", "scanners.semgrep.engine_path"),
    _move("semgrep_engine_sha256", "scanners.semgrep.engine_sha256"),
    _move("semgrep_request_timeout_seconds", "scanners.semgrep.request_timeout_seconds"),
    _move("semgrep_max_source_bytes", "scanners.semgrep.max_source_bytes"),
    _move("profile_name", "role", "role"),
    _move("dangerous_tool_posture", "tools.dangerous_posture"),
    _move("disabled_scanners", "scanners.<id>.enabled", "scanners"),
    _move("semgrep_enabled", "scanners.semgrep.enabled", "scanners"),
    _move("enabled", "enabled", "arm"),
    _move(
        "detect_rtl_override",
        None,
        "drop",
        "does not change a scan result, so it was removed",
    ),
    _move("fold_leet", None, "drop", "does not change a scan result, so it was removed"),
    _move(
        "session_secret",
        None,
        "drop",
        f"is not a setting and was not copied. {_where_secret('session_secret')}",
    ),
    _move(
        "hash_key",
        None,
        "drop",
        f"is not a setting and was not copied. {_where_secret('hash_key')}",
    ),
    _move(
        "host_id",
        None,
        "drop",
        "is not a setting. The host supplies it beside the config, and the value was not copied.",
    ),
)

PROFILE_TO_ROLE: Final[Mapping[str, str]] = MappingProxyType(
    {
        "general": "general",
        "code_generation": "coding",
        "customer_service": "support",
        "research": "research",
        "admin": "admin",
    }
)
# The switch of each optional scanner that 0.5 also had, and the ids it had besides.
SCANNER_ENABLED: Final[Mapping[str, str]] = MappingProxyType(
    {
        "prompt_guard": "scanners.prompt_guard.enabled",
        "presidio": "scanners.presidio.enabled",
        "semgrep": "scanners.semgrep.enabled",
    }
)
REMOVED_SCANNERS: Final = ("llm_guard", "llama_firewall")

_NO_EFFECT = "It did not change a scan result, so 0.6 removed it. Delete it."
_BESIDE = ("enabled", "role")
_BY_NAME = {move.old: move for move in MOVES}


def _listed(names: Iterable[str]) -> str:
    *first, last = names
    return f"{', '.join(first)} and {last}" if first else last


def _written(path: str, *, document: bool, value: str = "...") -> str:
    """How to write ``path`` now: in a settings document, or in ``PetasosConfig``."""
    if document and path not in _BESIDE:
        path = f"overrides.{path}"
    for part in reversed(path.split(".")):
        value = f'{{"{part}": {value}}}'
    if path in _BESIDE and not document:
        return f"petasos.resolve({value}).config"
    return value


def old_setting_advice(name: str, *, document: bool = False) -> str | None:
    """How to write a 0.5 setting now, or ``None`` for a name 0.5 did not have.

    ``document`` is True for a settings document, which holds the configuration
    under ``overrides``. The advice shows the new form with ``...`` for the value.
    """
    move = _BY_NAME.get(name)
    if move is None:
        return None
    if name in ("detect_rtl_override", "fold_leet"):
        return _NO_EFFECT
    if name in ("hash_key", "session_secret"):
        return f"It is a secret, not a setting. {_where_secret(name)}"
    if name == "host_id":
        return (
            "It is not a setting. Hermes supplies its own. "
            "In the library, pass host_id=... to petasos.Pipeline."
        )
    if name == "disabled_scanners":
        off = _written("scanners.<id>.enabled", document=document, value='"off"')
        return (
            f"Since 0.6 write {off} for each scanner it lists of {_listed(SCANNER_ENABLED)}. "
            f"{_listed(REMOVED_SCANNERS)} were removed, so leave them out."
        )
    if name == "enabled" and not document:
        return 'It is chosen beside the configuration, with petasos.resolve({"enabled": ...}).'
    assert move.path is not None
    advice = f"Since 0.6 write {_written(move.path, document=document)}"
    if name == "semgrep_enabled":
        return f'{advice}, with "on" for true and "off" for false.'
    if name == "profile_name":
        renamed = [f'"{new}" for {old}' for old, new in PROFILE_TO_ROLE.items() if old != new]
        return f"{advice}, with {_listed(renamed)}. The other profiles keep their names."
    return f"{advice}."


def old_setting_read(name: str) -> str | None:
    """How to read a 0.5 setting from a config now, or ``None`` for a name 0.5 did not have."""
    move = _BY_NAME.get(name)
    if move is None:
        return None
    if name == "semgrep_enabled":
        return f'Since 0.6 write config.{move.path} != "off". It is text now, not true or false.'
    if move.kind in ("leaf", "scanners") and move.path is not None and "<" not in move.path:
        return f"Since 0.6 read config.{move.path}."
    if move.path in _BESIDE:
        return f"It is chosen beside the config: read petasos.resolve(...).settings.{move.path}."
    if name == "disabled_scanners":
        return (
            "Since 0.6 each scanner has its own: Presidio is disabled when "
            'config.scanners.presidio.enabled == "off".'
        )
    return old_setting_advice(name)
