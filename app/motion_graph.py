"""Multi-hub directed motion graph and shortest-path transition router."""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, replace
from typing import Any

from app.models import PetManifest, TransitionSpec


@dataclass(frozen=True)
class HubEdgeDefinition:
    """Canonical base transition video edge in the 12-edge multi-hub graph."""

    from_state: str
    to_state: str
    bidirectional: bool = True
    mirror_pair: tuple[str, str] | None = None
    interruptible: bool = True
    weight: float = 1.0

    @property
    def key(self) -> str:
        return f"{self.from_state}->{self.to_state}"


MULTI_HUB_TRANSITION_EDGES: tuple[HubEdgeDefinition, ...] = (
    HubEdgeDefinition("stand", "walk_right", bidirectional=True, mirror_pair=("stand", "walk_left")),
    HubEdgeDefinition("stand", "sleep", bidirectional=True),
    HubEdgeDefinition("stand", "easter_sploot", bidirectional=True),
    HubEdgeDefinition("stand", "easter_belly", bidirectional=True),
    HubEdgeDefinition("stand", "easter_pillow", bidirectional=True),
    HubEdgeDefinition("walk_left", "walk_right", bidirectional=True),
    HubEdgeDefinition("easter_sploot", "sleep", bidirectional=True),
    HubEdgeDefinition("easter_sploot", "easter_belly", bidirectional=True),
    HubEdgeDefinition("easter_sploot", "easter_pillow", bidirectional=True),
    HubEdgeDefinition(
        "easter_sploot",
        "walk_right",
        bidirectional=True,
        mirror_pair=("easter_sploot", "walk_left"),
    ),
    HubEdgeDefinition("stand", "drag", bidirectional=False),
    HubEdgeDefinition("fall", "stand", bidirectional=False),
)

SEATED_MICRO_STATES: frozenset[str] = frozenset({"stand", "patpat", "feed", "sulk"})
DIRECTED_WALKS = frozenset({"walk_left", "walk_right"})

SEATED_CROSSFADE_MS: int = 150
FALLBACK_CROSSFADE_MS: int = 180


@dataclass(frozen=True)
class TransitionStep:
    """Single directed transition step resolved to its root TransitionSpec."""

    spec: TransitionSpec
    from_state: str
    to_state: str
    reverse: bool = False
    mirror: bool = False
    interruptible: bool = True
    weight: float = 1.0

    @property
    def starts_left(self) -> bool:
        source = self.spec.to_state if self.reverse else self.spec.from_state
        return (source == "walk_left") ^ self.mirror

    @property
    def ends_left(self) -> bool:
        destination = self.spec.from_state if self.reverse else self.spec.to_state
        return (destination == "walk_left") ^ self.mirror


@dataclass(frozen=True)
class MotionRoute:
    """Planned transition sequence or crossfade fallback between two states."""

    from_state: str
    to_state: str
    steps: tuple[TransitionStep, ...]
    use_crossfade: bool
    crossfade_ms: int = FALLBACK_CROSSFADE_MS
    total_cost: float = 0.0

    @property
    def has_transitions(self) -> bool:
        return bool(self.steps)


def _build_derived_manifest_entry(
    from_state: str,
    to_state: str,
    base_entry: dict[str, Any],
    *,
    reverse_of: str | None = None,
    mirror_of: str | None = None,
) -> dict[str, Any]:
    derived: dict[str, Any] = {
        "from_state": from_state,
        "to_state": to_state,
    }
    if reverse_of is not None:
        derived["reverse_of"] = reverse_of
    if mirror_of is not None:
        derived["mirror_of"] = mirror_of
    for meta_key in ("fps", "frame_count", "interruptible", "weight"):
        if meta_key in base_entry:
            derived[meta_key] = base_entry[meta_key]
    return derived


def expand_multi_hub_manifest_entries(
    base_edges_present: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Expand generated base multi-hub transition entries with legal reverse/mirror aliases.

    Unidirectional edges (`stand->drag`, `fall->stand`) never generate reverse aliases.
    Explicit entries already present in `base_edges_present` are preserved intact.
    """
    result: dict[str, dict[str, Any]] = {}
    for key, entry in base_edges_present.items():
        copied = dict(entry)
        if "from_state" not in copied and "from" not in copied and "->" in key:
            lhs, rhs = key.split("->", 1)
            copied["from_state"] = lhs.strip()
            copied.setdefault("to_state", rhs.strip())
        result[key] = copied

    for edge_def in MULTI_HUB_TRANSITION_EDGES:
        base_entry = result.get(edge_def.key)
        if base_entry is None:
            continue

        base_entry.setdefault("from_state", edge_def.from_state)
        base_entry.setdefault("to_state", edge_def.to_state)

        if edge_def.bidirectional:
            rev_key = f"{edge_def.to_state}->{edge_def.from_state}"
            if rev_key not in result:
                result[rev_key] = _build_derived_manifest_entry(
                    edge_def.to_state,
                    edge_def.from_state,
                    base_entry,
                    reverse_of=edge_def.key,
                )

        if edge_def.mirror_pair is not None:
            m_from, m_to = edge_def.mirror_pair
            mir_key = f"{m_from}->{m_to}"
            if mir_key not in result:
                result[mir_key] = _build_derived_manifest_entry(
                    m_from,
                    m_to,
                    base_entry,
                    mirror_of=edge_def.key,
                )
            if edge_def.bidirectional:
                mir_rev_key = f"{m_to}->{m_from}"
                if mir_rev_key not in result:
                    result[mir_rev_key] = _build_derived_manifest_entry(
                        m_to,
                        m_from,
                        base_entry,
                        reverse_of=mir_key,
                    )

    return result


class MotionGraph:
    """Directed transition graph with hop-bounded shortest-path routing."""

    def __init__(
        self,
        adjacency: dict[str, list[TransitionStep]] | None = None,
        *,
        max_hops: int = 3,
    ) -> None:
        self._max_hops: int = max(0, int(max_hops))
        self._adjacency: dict[str, tuple[TransitionStep, ...]] = {}
        if adjacency:
            for state, steps in adjacency.items():
                ordered = sorted(
                    steps,
                    key=lambda s: (
                        max(1e-6, float(s.weight)),
                        s.to_state,
                        s.spec.key,
                        s.reverse,
                        s.mirror,
                    ),
                )
                self._adjacency[state] = tuple(ordered)

    @property
    def max_hops(self) -> int:
        return self._max_hops

    @staticmethod
    def _resolve_root_transition(
        manifest: PetManifest,
        spec: TransitionSpec,
    ) -> tuple[TransitionSpec, bool, bool]:
        current = spec
        reverse = False
        mirror = False
        visited: set[str] = {current.key}
        while True:
            rev_key = current.reverse_of
            mir_key = current.mirror_of
            if rev_key is None and mir_key is None:
                break
            if rev_key is not None and mir_key is not None and rev_key != mir_key:
                break
            next_key = rev_key if rev_key is not None else mir_key
            if next_key is None or next_key in visited:
                break
            target = manifest.transition_by_key(next_key)
            if target is None:
                break
            visited.add(next_key)
            if rev_key is not None:
                reverse = not reverse
            if mir_key is not None:
                mirror = not mirror
            current = target
        return current, reverse, mirror

    @classmethod
    def from_manifest(cls, manifest: PetManifest, *, max_hops: int = 3) -> MotionGraph:
        """Build a directed graph faithfully from all transitions declared in `manifest`."""
        adjacency: dict[str, list[TransitionStep]] = {}
        for spec in manifest.transitions:
            root_spec, reverse, mirror = cls._resolve_root_transition(manifest, spec)
            step = TransitionStep(
                spec=root_spec,
                from_state=spec.from_state,
                to_state=spec.to_state,
                reverse=reverse,
                mirror=mirror,
                interruptible=spec.interruptible,
                weight=max(1e-6, float(spec.weight)),
            )
            adjacency.setdefault(spec.from_state, []).append(step)
        return cls(adjacency, max_hops=max_hops)

    expand_multi_hub_manifest_entries = staticmethod(expand_multi_hub_manifest_entries)

    def neighbors(self, state: str) -> list[TransitionStep]:
        """Return all direct outgoing transition steps from `state`."""
        return list(self._adjacency.get(state, ()))

    def find_route(self, from_state: str, to_state: str, *, facing_left: bool | None = None) -> MotionRoute:
        """Find minimum-weight, minimum-hop route within `max_hops`, or crossfade fallback."""
        if from_state == to_state:
            return MotionRoute(
                from_state=from_state,
                to_state=to_state,
                steps=(),
                use_crossfade=False,
                crossfade_ms=0,
                total_cost=0.0,
            )

        if from_state in SEATED_MICRO_STATES and to_state in SEATED_MICRO_STATES:
            return MotionRoute(
                from_state=from_state,
                to_state=to_state,
                steps=(),
                use_crossfade=True,
                crossfade_ms=SEATED_CROSSFADE_MS,
                total_cost=0.0,
            )

        if self._max_hops <= 0:
            return MotionRoute(
                from_state=from_state,
                to_state=to_state,
                steps=(),
                use_crossfade=True,
                crossfade_ms=FALLBACK_CROSSFADE_MS,
                total_cost=math.inf,
            )

        # Heap items: (total_cost, hops, state_path, step_keys, tie_seq, current_state, steps)
        seq = 0
        heap: list[
            tuple[
                float,
                int,
                tuple[str, ...],
                tuple[str, ...],
                int,
                str,
                tuple[TransitionStep, ...],
            ]
        ] = [(0.0, 0, (from_state,), (), seq, from_state, ())]
        if facing_left is None:
            facing_left = from_state == "walk_left"
        settled: set[tuple[str, bool, int]] = set()

        while heap:
            total_cost, hops, path_states, step_keys, _, current, steps = heapq.heappop(heap)
            if current == to_state:
                return MotionRoute(
                    from_state=from_state,
                    to_state=to_state,
                    steps=steps,
                    use_crossfade=False,
                    crossfade_ms=0,
                    total_cost=total_cost,
                )

            current_left = steps[-1].ends_left if steps else facing_left
            state_hops = (current, current_left, hops)
            if state_hops in settled:
                continue
            settled.add(state_hops)

            if hops >= self._max_hops:
                continue

            for step in self._adjacency.get(current, ()):
                nxt = step.to_state
                if current_left != step.starts_left:
                    # Resting poses can play their whole clip reflected. A walk has
                    # a fixed direction and must use the matching alias or turn clip.
                    if current in DIRECTED_WALKS or nxt in DIRECTED_WALKS:
                        continue
                    step = replace(step, mirror=not step.mirror)
                next_hops = hops + 1
                if (nxt, step.ends_left, next_hops) in settled:
                    continue
                next_cost = total_cost + max(1e-6, float(step.weight))
                seq += 1
                heapq.heappush(
                    heap,
                    (
                        next_cost,
                        next_hops,
                        path_states + (nxt,),
                        step_keys + (step.spec.key,),
                        seq,
                        nxt,
                        steps + (step,),
                    ),
                )

        return MotionRoute(
            from_state=from_state,
            to_state=to_state,
            steps=(),
            use_crossfade=True,
            crossfade_ms=FALLBACK_CROSSFADE_MS,
            total_cost=math.inf,
        )
