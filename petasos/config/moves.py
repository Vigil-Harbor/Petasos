"""Where each setting of the flat 0.5 configuration went.

Migration converts a stored section with this table. A rejected setting name
is looked up here too, so the error can say what the name is called now.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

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
        "is not a setting and was not copied. Set PETASOS_SESSION_SECRET in the environment.",
    ),
    _move(
        "hash_key",
        None,
        "drop",
        "is not a setting and was not copied. Set PETASOS_HASH_KEY in the environment.",
    ),
    _move(
        "host_id",
        None,
        "drop",
        "is not a setting. The host supplies it beside the config, and the value was not copied.",
    ),
)

_SECRET = "It is a secret, not a setting. Pass it in petasos.Secrets."
_NO_EFFECT = "It did not change a scan result, so 0.6 removed it."
_ADVICE = {
    "detect_rtl_override": _NO_EFFECT,
    "disabled_scanners": 'Since 0.6 each optional scanner has its own "scanners.<id>.enabled".',
    "enabled": "It is chosen beside the configuration, with petasos.Settings.",
    "fold_leet": _NO_EFFECT,
    "hash_key": _SECRET,
    "profile_name": "Since 0.6 a role replaces it. Choose one with petasos.Settings.",
    "session_secret": _SECRET,
}
_PATHS = {move.old: move.path for move in MOVES if move.path is not None}


def old_setting_advice(name: str) -> str | None:
    """What a 0.5 setting name is called now, or ``None`` for any other name."""
    advice = _ADVICE.get(name)
    if advice is not None:
        return advice
    path = _PATHS.get(name)
    return None if path is None else f'Since 0.6 it is "{path}".'
