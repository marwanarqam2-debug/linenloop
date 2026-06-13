"""The load-balancing allocation engine: exact, deterministic.

``cheapest`` fills lowest transport price first (own demand is
free); ``constraint_first`` fills the least-utilised node first;
``balanced`` splits each source proportionally to remaining
capacity by largest remainder, redistributing what link ceilings
refuse. Sources process highest priority, then highest
own-utilisation, then code. Gram, piece and link ceilings always
hold; unplaceable demand is reported unallocated, never squeezed
past capacity or dropped. Pieces follow grams per source by
largest remainder, capped at remaining piece capacity.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction

from linenloop.errors import ValidationError
from linenloop.flow_common import largest_remainder, transport_cents, utilisation_bps

STRATEGIES = ("balanced", "cheapest", "constraint_first", "manual")


@dataclass(frozen=True)
class ServingNode:
    node_id: int
    code: str
    capacity_grams: int
    capacity_pieces: int


@dataclass(frozen=True)
class SourceDemand:
    node_id: int
    code: str
    demand_grams: int
    demand_pieces: int
    priority_bps: int
    own_capacity_grams: int


@dataclass(frozen=True)
class LinkTerms:
    cents_per_tonne: int
    capacity_grams: int


@dataclass
class AllocationRow:
    source_node_id: int
    source_code: str
    serving_node_id: int
    serving_code: str
    grams: int
    pieces: int = 0
    transport_cents: int = 0


@dataclass
class AllocationResult:
    rows: list[AllocationRow] = field(default_factory=list)
    total_demand_grams: int = 0
    total_allocated_grams: int = 0
    total_transport_cents: int = 0
    peak_utilisation_bps: int = 0
    serving_totals: dict[int, int] = field(default_factory=dict)
    serving_transport: dict[int, int] = field(default_factory=dict)

    @property
    def total_unallocated_grams(self) -> int:
        return self.total_demand_grams - self.total_allocated_grams


def allocate(
    sources: list[SourceDemand],
    serving: dict[int, ServingNode],
    links: dict[tuple[int, int], LinkTerms],
    strategy: str,
) -> AllocationResult:
    """Allocate every source under ``strategy``; see module docstring."""
    if strategy not in STRATEGIES or strategy == "manual":
        raise ValidationError(f"allocation strategy must be one of {', '.join(STRATEGIES[:-1])}")
    result = AllocationResult(total_demand_grams=sum(source.demand_grams for source in sources))
    gram_room = {node_id: node.capacity_grams for node_id, node in serving.items()}
    piece_room = {node_id: node.capacity_pieces for node_id, node in serving.items()}
    link_room = {pair: terms.capacity_grams for pair, terms in links.items()}
    for source in sources:
        if source.demand_grams == 0:
            continue
        placed = _place_source(source, serving, links, strategy, gram_room, piece_room, link_room)
        _assign_pieces(source, placed, piece_room)
        for row in placed:
            if row.grams <= 0:
                continue
            result.rows.append(row)
            result.total_allocated_grams += row.grams
            result.total_transport_cents += row.transport_cents
            result.serving_totals[row.serving_node_id] = (
                result.serving_totals.get(row.serving_node_id, 0) + row.grams
            )
            result.serving_transport[row.serving_node_id] = (
                result.serving_transport.get(row.serving_node_id, 0) + row.transport_cents
            )
    result.peak_utilisation_bps = max(
        (
            utilisation_bps(result.serving_totals.get(node_id, 0), node.capacity_grams)
            for node_id, node in serving.items()
        ),
        default=0,
    )
    result.rows.sort(key=lambda row: (row.source_code, row.serving_code))
    return result


def _candidates(
    source: SourceDemand,
    serving: dict[int, ServingNode],
    links: dict[tuple[int, int], LinkTerms],
) -> list[tuple[ServingNode, LinkTerms]]:
    """Serving nodes reachable from ``source`` (itself, free, included)."""
    found: list[tuple[ServingNode, LinkTerms]] = []
    for node in sorted(serving.values(), key=lambda n: n.code):
        if node.node_id == source.node_id:
            found.append((node, LinkTerms(0, source.demand_grams)))
        elif (source.node_id, node.node_id) in links:
            found.append((node, links[(source.node_id, node.node_id)]))
    return found


def _room(
    source: SourceDemand,
    node: ServingNode,
    gram_room: dict[int, int],
    piece_room: dict[int, int],
    link_room: dict[tuple[int, int], int],
    placed_grams: dict[int, int] | None = None,
) -> int:
    """Grams ``node`` can still take from ``source`` under every ceiling."""
    room = gram_room[node.node_id]
    if node.node_id != source.node_id:
        room = min(room, link_room.get((source.node_id, node.node_id), 0))
    if source.demand_pieces > 0 and source.demand_grams > 0:
        # Pieces follow grams proportionally, so piece room bounds
        # the grams this source may place here.
        piece_bound = piece_room[node.node_id] * source.demand_grams // source.demand_pieces
        room = min(room, piece_bound - (placed_grams or {}).get(node.node_id, 0))
    return max(0, room)


def _place(
    source: SourceDemand,
    node: ServingNode,
    terms: LinkTerms,
    grams: int,
    gram_room: dict[int, int],
    link_room: dict[tuple[int, int], int],
    placed: list[AllocationRow],
) -> None:
    gram_room[node.node_id] -= grams
    if node.node_id != source.node_id:
        link_room[(source.node_id, node.node_id)] -= grams
    for row in placed:
        if row.serving_node_id == node.node_id:
            row.grams += grams
            row.transport_cents = transport_cents(row.grams, terms.cents_per_tonne)
            return
    placed.append(
        AllocationRow(
            source_node_id=source.node_id,
            source_code=source.code,
            serving_node_id=node.node_id,
            serving_code=node.code,
            grams=grams,
            transport_cents=transport_cents(grams, terms.cents_per_tonne),
        )
    )


def _place_source(
    source: SourceDemand,
    serving: dict[int, ServingNode],
    links: dict[tuple[int, int], LinkTerms],
    strategy: str,
    gram_room: dict[int, int],
    piece_room: dict[int, int],
    link_room: dict[tuple[int, int], int],
) -> list[AllocationRow]:
    candidates = _candidates(source, serving, links)
    placed: list[AllocationRow] = []
    placed_grams: dict[int, int] = {}
    remaining = source.demand_grams
    if strategy == "balanced":
        while remaining > 0:
            open_candidates = [
                (node, terms)
                for node, terms in candidates
                if _room(source, node, gram_room, piece_room, link_room, placed_grams) > 0
            ]
            if not open_candidates:
                break
            rooms = [
                _room(source, node, gram_room, piece_room, link_room, placed_grams)
                for node, _ in open_candidates
            ]
            shares = largest_remainder(min(remaining, sum(rooms)), rooms)
            progressed = False
            for (node, terms), room, share in zip(open_candidates, rooms, shares, strict=True):
                grams = min(share, room, remaining)
                if grams > 0:
                    _place(source, node, terms, grams, gram_room, link_room, placed)
                    placed_grams[node.node_id] = placed_grams.get(node.node_id, 0) + grams
                    remaining -= grams
                    progressed = True
            if not progressed:
                break
        return placed
    if strategy == "cheapest":
        ordered = sorted(candidates, key=lambda pair: (pair[1].cents_per_tonne, pair[0].code))
    else:  # constraint_first: least utilised serving node first
        ordered = sorted(
            candidates,
            key=lambda pair: (
                Fraction(
                    pair[0].capacity_grams - gram_room[pair[0].node_id],
                    pair[0].capacity_grams,
                )
                if pair[0].capacity_grams > 0
                else Fraction(1),
                pair[1].cents_per_tonne,
                pair[0].code,
            ),
        )
    for node, terms in ordered:
        if remaining <= 0:
            break
        grams = min(remaining, _room(source, node, gram_room, piece_room, link_room, placed_grams))
        if grams > 0:
            _place(source, node, terms, grams, gram_room, link_room, placed)
            placed_grams[node.node_id] = placed_grams.get(node.node_id, 0) + grams
            remaining -= grams
    return placed


def _assign_pieces(
    source: SourceDemand, placed: list[AllocationRow], piece_room: dict[int, int]
) -> None:
    """Split a source's pieces over its rows by grams, cap-respecting."""
    total_grams = sum(row.grams for row in placed)
    if source.demand_pieces <= 0 or total_grams <= 0:
        return
    # Pieces for the unallocated gram share stay unallocated too.
    pieces = source.demand_pieces * total_grams // source.demand_grams
    shares = largest_remainder(pieces, [row.grams for row in placed])
    excess = 0
    for row, share in zip(placed, shares, strict=True):
        row.pieces = min(share, piece_room[row.serving_node_id])
        excess += share - row.pieces
    for row in placed:
        if excess <= 0:
            break
        room = piece_room[row.serving_node_id] - row.pieces
        moved = min(room, excess)
        row.pieces += moved
        excess -= moved
    for row in placed:
        piece_room[row.serving_node_id] -= row.pieces
