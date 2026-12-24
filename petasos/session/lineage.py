"""Retain host-asserted ancestry without calling back into the risk tracker.

See docs/architecture/rationale.md, "Lineage lock order"."""

from __future__ import annotations

import logging
import threading
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from petasos.config.sections import PetasosConfig

_logger = logging.getLogger(__name__)


class LineageRegistry:
    """Thread-safe store of ``child -> (parent, registered_monotonic)`` edges.

    ``monotonic`` must be the clock the tracker beside this registry reads, so
    an edge and the session it keeps alive expire on the same time. Without
    one, both read ``time.monotonic``.

    An edge that expired, or whose child's session was evicted, passes on no
    risk score and keeps no parent alive. It is still remembered, because a
    stop reaches every helper below the stopped conversation however old the
    link is.
    """

    def __init__(
        self, config: PetasosConfig, *, monotonic: Callable[[], float] | None = None
    ) -> None:
        self._monotonic = monotonic
        self._config = config
        self._apply_bounds(config)
        self._lock = threading.Lock()
        # Oldest registration first. The flag is false once a link is let go.
        self._edges: dict[str, tuple[str, float, bool]] = {}
        self._children: dict[str, set[str]] = {}

    @property
    def config(self) -> PetasosConfig:
        """The config tree this registry reads."""
        return self._config

    def _now(self) -> float:
        return time.monotonic() if self._monotonic is None else self._monotonic()

    def _apply_bounds(self, config: PetasosConfig) -> None:
        lineage = config.tools.lineage
        self._max_depth = lineage.max_depth
        self._max_edges = lineage.max_edges
        self._edge_ttl = lineage.edge_ttl_seconds

    def apply_config(self, new_config: PetasosConfig) -> None:
        """Apply cached lineage bounds under the registry lock, preserving edges.

        An edge that has expired is let go first, so a longer lifetime does not
        bring it back.
        """
        now = self._now()
        with self._lock:
            for child in tuple(self._edges):
                if not self._live(child, now):
                    self._let_go(child)
            self._config = new_config
            self._apply_bounds(new_config)

    def register(self, child: str, parent: str) -> None:
        """Record (or re-parent) the ``child -> parent`` edge.

        Rejects empty ids and a self-edge (``child == parent``). If ``child``
        already has an edge it is updated **in place** (last-writer-wins, so a
        re-parented child points at its newest parent and a stale clean parent
        cannot mask an escalating one) — an in-place update is *not* a new
        insertion, so it never evicts an unrelated oldest edge. A genuinely new
        ``child`` key enforces ``lineage_max_edges`` as it stands now, so a lowered
        limit takes effect here. The oldest edges that are no longer live go first,
        then the oldest live ones. A stopped helper stays stopped without its edge.
        """
        if not child or not parent:
            _logger.warning(
                "lineage.register rejected empty id (child=%r parent=%r)", child, parent
            )
            return
        if child == parent:
            _logger.warning("lineage.register rejected self-edge (id=%r)", child)
            return
        now = self._now()
        with self._lock:
            # Reparenting must not evict an unrelated edge.
            excess = len(self._edges) + 1 - self._max_edges
            if child not in self._edges and excess > 0:
                for spare in sorted(self._edges, key=lambda c: self._live(c, now))[:excess]:
                    self._unlink(spare)
            self._unlink(child)
            self._edges[child] = (parent, now, True)
            self._children.setdefault(parent, set()).add(child)

    def unregister(self, child: str) -> None:
        """Drop the edge of a ``child`` that finished. Idempotent.

        Helpers that ``child`` started may still run. While it has any, its own
        edge is only let go, so a stop further up still reaches them.
        """
        with self._lock:
            if child in self._children:
                self._let_go(child)
            else:
                self._unlink(child)

    def let_go(self, child: str) -> None:
        """Stop ``child``'s edge from passing on risk or keeping its parent alive."""
        with self._lock:
            self._let_go(child)

    def descendants(self, session_id: str) -> list[str]:
        """Every helper below ``session_id``, however old its link, nearest first."""
        with self._lock:
            found = [session_id]
            seen = {session_id}
            for current in found:
                new = self._children.get(current, set()) - seen
                seen |= new
                found.extend(sorted(new))
            return found[1:]

    def _live(self, child: str, now: float) -> bool:
        _parent, registered, kept = self._edges[child]
        return kept and now - registered <= self._edge_ttl

    def _let_go(self, child: str) -> None:
        edge = self._edges.get(child)
        if edge is not None:
            self._edges[child] = (edge[0], edge[1], False)

    def _unlink(self, child: str) -> None:
        edge = self._edges.pop(child, None)
        if edge is not None:
            siblings = self._children[edge[0]]
            siblings.discard(child)
            if not siblings:
                del self._children[edge[0]]

    def ancestors(self, session_id: str) -> list[str]:
        """Return a **snapshot** list of ancestor ids, nearest-first.

        Built entirely under the lock and returned by value (the lock is
        released on return — the guard then reads the tracker per ancestor with
        no registry lock held, keeping the two locks strictly sequential).
        Bounded by ``lineage_max_depth`` and a ``visited`` set (cycle-safe), and
        stops at the first edge older than ``lineage_edge_ttl_seconds``.
        """
        now = self._now()
        result: list[str] = []
        with self._lock:
            visited: set[str] = {session_id}
            current = session_id
            while len(result) < self._max_depth:
                if current not in self._edges or not self._live(current, now):
                    break
                parent = self._edges[current][0]
                if parent in visited:
                    break
                result.append(parent)
                visited.add(parent)
                current = parent
        return result

    def is_pinned(self, session_id: str) -> bool:
        """True iff ``session_id`` is the parent of >=1 *live* edge.

        "Live" = non-expired (monotonic TTL) and the child still registered
        (an unregistered child has no entry in ``_edges``). Cheap; takes only
        the registry lock. Reads the same clock as ``FrequencyTracker`` so the
        pin window and the session-TTL window agree.

        This is the predicate ``FrequencyTracker`` consults to keep a tier-1/2
        parent alive while a child references it. It MUST stay O(small) and
        non-blocking, and must never call back into the tracker.
        """
        now = self._now()
        with self._lock:
            return any(self._live(child, now) for child in self._children.get(session_id, ()))
