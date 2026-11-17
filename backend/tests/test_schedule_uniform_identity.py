"""Byte-identity pins for the uniform (pre-feature) scheduler path.

These tests guard Requirement 2's backward-compatibility guarantee: a Protocol
whose ``schedule`` is ``None`` must produce an Activation_Plan whose activated
participant set, activation ordering, and per-round assignments are *identical*
to the Legacy_Scheduler output for the same inputs — for both ``schedule`` (flat
plan) and ``schedule_by_round`` (per-round grouping).

The strategy is to **pin** the legacy output as hard-coded literals (an
independent oracle, not re-derived from the scheduler) for the existing protocol
fixtures across every uniform mechanism/ordering combination
(sequential/simultaneous/hybrid, fixed/randomized) and the gold templates, then
assert the live uniform path matches those pins exactly. If the uniform path
ever drifts, these literals will fail, proving the drift.

Validates: Requirements 2.1, 2.2, 2.3
"""

import pytest

from mad.engine import (
    DebateGraph,
    schedule,
    schedule_by_round,
)
from mad.taxonomy import templates
from mad.taxonomy.schema import Phase, Protocol


# ---------------------------------------------------------------------------
# Helpers — mirror the construction helpers used by test_engine_protocol.py.
# ---------------------------------------------------------------------------


def _graph(node_ids, edges=None):
    """Build a bare DebateGraph over ``node_ids`` with optional explicit arcs."""
    return DebateGraph(node_ids, edges or [])


def _fc_graph(node_ids):
    """A fully-connected DebateGraph over ``node_ids``."""
    arcs = [(u, v) for u in node_ids for v in node_ids if u != v]
    return _graph(node_ids, arcs)


def _shape(plan):
    """Compact view of a flat plan: list of (round_index, mode, active-tuple)."""
    return [(s.round_index, s.mode, s.active) for s in plan]


def _grouped_shape(grouped):
    """Compact view of a per-round grouping: list of lists of step tuples."""
    return [[(s.round_index, s.mode, s.active) for s in group] for group in grouped]


def _regroup(shape, round_count):
    """Group a flat ``_shape`` list into ``round_count`` buckets by round_index.

    An independent re-implementation of the grouping contract (NOT calling the
    scheduler) so the per-round pins can be derived from the flat pins without
    trusting ``schedule_by_round``.
    """
    buckets = [[] for _ in range(round_count)]
    for round_index, mode, active in shape:
        buckets[round_index].append((round_index, mode, active))
    return buckets


THREE = ["alice", "bob", "carol"]


# ---------------------------------------------------------------------------
# Sequential — fixed ordering (explicit order)
# ---------------------------------------------------------------------------


def test_uniform_sequential_fixed_matches_pinned_legacy_output():
    graph = _fc_graph(THREE)
    proto = Protocol(
        mechanism="sequential", ordering="fixed", order=THREE, max_rounds=2
    )
    assert proto.schedule is None

    # Pinned legacy output: one sequential step per agent per round, in
    # protocol.order, rounds in sequence. N=3 * max_rounds=2 = 6 steps.
    pinned = [
        (0, "sequential", ("alice",)),
        (0, "sequential", ("bob",)),
        (0, "sequential", ("carol",)),
        (1, "sequential", ("alice",)),
        (1, "sequential", ("bob",)),
        (1, "sequential", ("carol",)),
    ]

    assert _shape(schedule(proto, graph)) == pinned
    assert _grouped_shape(schedule_by_round(proto, graph)) == _regroup(pinned, 2)


def test_uniform_sequential_fixed_fallback_to_declaration_order_matches_pin():
    # Empty order -> declaration order (carol, alice, bob) is the legacy fallback.
    decl = ["carol", "alice", "bob"]
    graph = _fc_graph(decl)
    proto = Protocol(mechanism="sequential", ordering="fixed", order=[], max_rounds=2)
    assert proto.schedule is None

    pinned = [
        (0, "sequential", ("carol",)),
        (0, "sequential", ("alice",)),
        (0, "sequential", ("bob",)),
        (1, "sequential", ("carol",)),
        (1, "sequential", ("alice",)),
        (1, "sequential", ("bob",)),
    ]

    assert _shape(schedule(proto, graph)) == pinned
    assert _grouped_shape(schedule_by_round(proto, graph)) == _regroup(pinned, 2)


def test_uniform_sequential_fixed_subset_order_matches_pin():
    graph = _fc_graph(THREE)
    proto = Protocol(
        mechanism="sequential", ordering="fixed", order=["bob", "alice"], max_rounds=2
    )
    assert proto.schedule is None

    pinned = [
        (0, "sequential", ("bob",)),
        (0, "sequential", ("alice",)),
        (1, "sequential", ("bob",)),
        (1, "sequential", ("alice",)),
    ]

    assert _shape(schedule(proto, graph)) == pinned
    assert _grouped_shape(schedule_by_round(proto, graph)) == _regroup(pinned, 2)


# ---------------------------------------------------------------------------
# Sequential — randomized ordering (seeded determinism)
# ---------------------------------------------------------------------------


def test_uniform_sequential_randomized_matches_pinned_legacy_output():
    # The legacy randomized path seeds one RNG once and shuffles each round
    # independently from it. Pin the exact permutations produced for seed=7 so
    # any change to the ordering (participant set, per-round assignment, or the
    # RNG-seeding discipline) is caught.
    graph = _fc_graph(THREE)
    proto = Protocol(mechanism="sequential", ordering="randomized", max_rounds=3)
    assert proto.schedule is None

    pinned = [
        (0, "sequential", ("carol",)),
        (0, "sequential", ("alice",)),
        (0, "sequential", ("bob",)),
        (1, "sequential", ("carol",)),
        (1, "sequential", ("alice",)),
        (1, "sequential", ("bob",)),
        (2, "sequential", ("bob",)),
        (2, "sequential", ("carol",)),
        (2, "sequential", ("alice",)),
    ]

    actual = _shape(schedule(proto, graph, seed=7))

    # Structural invariants independent of the specific pin values.
    assert len(actual) == len(THREE) * 3
    for r in range(3):
        round_nodes = sorted(a for ri, _, (a,) in actual if ri == r)
        assert round_nodes == sorted(THREE)

    # Exact byte-identity to the pinned legacy permutations.
    assert actual == pinned
    assert _grouped_shape(schedule_by_round(proto, graph, seed=7)) == _regroup(
        pinned, 3
    )


def test_uniform_sequential_randomized_same_seed_reproduces_pin():
    graph = _fc_graph(THREE)
    proto = Protocol(mechanism="sequential", ordering="randomized", max_rounds=3)
    first = _shape(schedule(proto, graph, seed=7))
    second = _shape(schedule(proto, graph, seed=7))
    assert first == second


# ---------------------------------------------------------------------------
# Simultaneous
# ---------------------------------------------------------------------------


def test_uniform_simultaneous_matches_pinned_legacy_output():
    graph = _fc_graph(THREE)
    proto = Protocol(mechanism="simultaneous", max_rounds=3)
    assert proto.schedule is None

    # One simultaneous step per round containing every participant.
    pinned = [
        (0, "simultaneous", ("alice", "bob", "carol")),
        (1, "simultaneous", ("alice", "bob", "carol")),
        (2, "simultaneous", ("alice", "bob", "carol")),
    ]

    assert _shape(schedule(proto, graph)) == pinned
    assert _grouped_shape(schedule_by_round(proto, graph)) == _regroup(pinned, 3)


# ---------------------------------------------------------------------------
# Hybrid — phases compose within each round
# ---------------------------------------------------------------------------


def test_uniform_hybrid_fixed_phases_match_pinned_legacy_output():
    nodes = ["alice", "bob", "carol", "summarizer"]
    graph = _fc_graph(nodes)
    proto = Protocol(
        mechanism="hybrid",
        max_rounds=2,
        phases=[
            Phase(mechanism="simultaneous", participants=["alice", "bob", "carol"]),
            Phase(mechanism="sequential", participants=["summarizer"]),
        ],
    )
    assert proto.schedule is None

    # Per round: one simultaneous step (3 debaters), then one sequential step.
    pinned = [
        (0, "simultaneous", ("alice", "bob", "carol")),
        (0, "sequential", ("summarizer",)),
        (1, "simultaneous", ("alice", "bob", "carol")),
        (1, "sequential", ("summarizer",)),
    ]

    assert _shape(schedule(proto, graph)) == pinned
    assert _grouped_shape(schedule_by_round(proto, graph)) == _regroup(pinned, 2)


def test_uniform_hybrid_empty_participants_fallback_matches_pin():
    # Empty phase participants -> all nodes in declaration order (randomized is
    # not a phase concept; this exercises the fixed/declaration fallback path).
    graph = _fc_graph(THREE)
    proto = Protocol(
        mechanism="hybrid",
        max_rounds=1,
        phases=[
            Phase(mechanism="simultaneous", participants=[]),
            Phase(mechanism="sequential", participants=[]),
        ],
    )
    assert proto.schedule is None

    pinned = [
        (0, "simultaneous", ("alice", "bob", "carol")),
        (0, "sequential", ("alice",)),
        (0, "sequential", ("bob",)),
        (0, "sequential", ("carol",)),
    ]

    assert _shape(schedule(proto, graph)) == pinned
    assert _grouped_shape(schedule_by_round(proto, graph)) == _regroup(pinned, 1)


# ---------------------------------------------------------------------------
# Gold templates — the shipped fixtures must stay byte-identical.
# ---------------------------------------------------------------------------


def test_uniform_gold_chateval_s1_sequential_matches_pin():
    config = templates.chateval_s1()
    graph = DebateGraph.from_config(config)
    proto = config.interaction.protocol
    assert proto.schedule is None

    pinned = [
        (0, "sequential", ("alice",)),
        (0, "sequential", ("bob",)),
        (0, "sequential", ("carol",)),
        (1, "sequential", ("alice",)),
        (1, "sequential", ("bob",)),
        (1, "sequential", ("carol",)),
    ]

    assert _shape(schedule(proto, graph)) == pinned
    assert _grouped_shape(schedule_by_round(proto, graph)) == _regroup(
        pinned, proto.max_rounds
    )


def test_uniform_gold_chateval_s2_simultaneous_matches_pin():
    config = templates.chateval_s2()
    graph = DebateGraph.from_config(config)
    proto = config.interaction.protocol
    assert proto.schedule is None

    pinned = [
        (0, "simultaneous", ("alice", "bob", "carol")),
        (1, "simultaneous", ("alice", "bob", "carol")),
    ]

    assert _shape(schedule(proto, graph)) == pinned
    assert _grouped_shape(schedule_by_round(proto, graph)) == _regroup(
        pinned, proto.max_rounds
    )


def test_uniform_gold_chateval_s3_hybrid_matches_pin():
    config = templates.chateval_s3()
    graph = DebateGraph.from_config(config)
    proto = config.interaction.protocol
    assert proto.schedule is None

    pinned = [
        (0, "simultaneous", ("alice", "bob", "carol")),
        (0, "sequential", ("summarizer",)),
        (1, "simultaneous", ("alice", "bob", "carol")),
        (1, "sequential", ("summarizer",)),
    ]

    assert _shape(schedule(proto, graph)) == pinned
    assert _grouped_shape(schedule_by_round(proto, graph)) == _regroup(
        pinned, proto.max_rounds
    )


def test_uniform_gold_re_binary_debate_sequential_matches_pin():
    config = templates.re_binary_debate()
    graph = DebateGraph.from_config(config)
    proto = config.interaction.protocol
    assert proto.schedule is None

    order = ["functional-debater", "non-functional-debater", "judge"]
    pinned = [
        (r, "sequential", (node_id,))
        for r in range(2)  # max_rounds = 2
        for node_id in order
    ]

    assert _shape(schedule(proto, graph)) == pinned
    assert _grouped_shape(schedule_by_round(proto, graph)) == _regroup(
        pinned, proto.max_rounds
    )
