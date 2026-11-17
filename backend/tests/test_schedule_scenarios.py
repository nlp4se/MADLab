"""Unit tests for the scheduled activation path (``protocol.schedule``).

These exercise the scheduler's per-round ``RoundSpec`` expansion
(:func:`mad.engine.protocol.schedule` / :func:`schedule_by_round` when
``protocol.schedule`` is set). They complement the uniform-mechanism tests in
``test_engine_protocol.py`` and the schema tests in ``test_schedule_schema.py``.

Table-driven scenarios cover the representative shapes a non-uniform debate can
take: a moderator-solo opening round, two rounds with different ``fixed``
orders, a partial-participation subset, a sequential-then-simultaneous
progression, and a terminal judges-only round. For each scenario we assert the
round count (``len(schedule_by_round(...))``) and, for every emitted step, its
``round_index``, ``mode``, and active node set.

They depend only on the standard library + the ``mad`` package, so they run
without any third-party web dependency.

Validates: Requirements 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 3.8, 3.9,
4.1, 4.2, 4.3, 4.4, 4.5
"""

import pytest

from mad.engine import (
    DebateGraph,
    schedule,
    schedule_by_round,
)
from mad.taxonomy.schema import Protocol, RoundSpec


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _graph(node_ids, edges=None):
    """Build a bare DebateGraph over ``node_ids`` with optional explicit arcs."""
    return DebateGraph(node_ids, edges or [])


def _fc_graph(node_ids):
    """A fully-connected DebateGraph over ``node_ids``."""
    arcs = [(u, v) for u in node_ids for v in node_ids if u != v]
    return _graph(node_ids, arcs)


def _shape(plan):
    """Compact view of a plan: list of (round_index, mode, active-tuple)."""
    return [(s.round_index, s.mode, s.active) for s in plan]


# The participant universe used across scenarios.
NODES = ["moderator", "alice", "bob", "judge1", "judge2"]


# ---------------------------------------------------------------------------
# Table-driven scheduled scenarios
# ---------------------------------------------------------------------------
#
# Each row is (id, schedule, expected_shape) where expected_shape is the list of
# (round_index, mode, active-tuple) tuples the flat plan must equal. The round
# count is derived from the schedule length and checked against
# schedule_by_round below.

_SCENARIOS = [
    # 1) Moderator-solo opening round: a single sequential actor in round 0.
    pytest.param(
        [
            RoundSpec(
                mechanism="sequential",
                ordering="fixed",
                participants=["moderator"],
            ),
        ],
        [
            (0, "sequential", ("moderator",)),
        ],
        id="moderator-solo-opening",
    ),
    # 2) Two rounds with different fixed orders over the same debaters.
    pytest.param(
        [
            RoundSpec(
                mechanism="sequential",
                ordering="fixed",
                participants=["alice", "bob"],
                order=["alice", "bob"],
            ),
            RoundSpec(
                mechanism="sequential",
                ordering="fixed",
                participants=["alice", "bob"],
                order=["bob", "alice"],
            ),
        ],
        [
            (0, "sequential", ("alice",)),
            (0, "sequential", ("bob",)),
            (1, "sequential", ("bob",)),
            (1, "sequential", ("alice",)),
        ],
        id="two-rounds-different-fixed-orders",
    ),
    # 3) Partial-participation subset: only a subset of the universe acts.
    pytest.param(
        [
            RoundSpec(
                mechanism="sequential",
                ordering="fixed",
                participants=["alice"],
            ),
        ],
        [
            (0, "sequential", ("alice",)),
        ],
        id="partial-participation-subset",
    ),
    # 4) Sequential-then-simultaneous progression across two rounds.
    pytest.param(
        [
            RoundSpec(
                mechanism="sequential",
                ordering="fixed",
                participants=["alice", "bob"],
                order=["alice", "bob"],
            ),
            RoundSpec(
                mechanism="simultaneous",
                participants=["alice", "bob"],
            ),
        ],
        [
            (0, "sequential", ("alice",)),
            (0, "sequential", ("bob",)),
            (1, "simultaneous", ("alice", "bob")),
        ],
        id="sequential-then-simultaneous",
    ),
    # 5) Terminal judges-only round after a debate round.
    pytest.param(
        [
            RoundSpec(
                mechanism="simultaneous",
                participants=["alice", "bob"],
            ),
            RoundSpec(
                mechanism="sequential",
                ordering="fixed",
                participants=["judge1", "judge2"],
                order=["judge1", "judge2"],
            ),
        ],
        [
            (0, "simultaneous", ("alice", "bob")),
            (1, "sequential", ("judge1",)),
            (1, "sequential", ("judge2",)),
        ],
        id="terminal-judges-only",
    ),
]


@pytest.mark.parametrize("round_specs, expected_shape", _SCENARIOS)
def test_scheduled_scenarios_flat_plan(round_specs, expected_shape):
    """The flat plan matches the expected (round_index, mode, active) shape."""
    graph = _fc_graph(NODES)
    proto = Protocol(schedule=round_specs, max_rounds=1)
    plan = schedule(proto, graph)
    assert _shape(plan) == expected_shape


@pytest.mark.parametrize("round_specs, expected_shape", _SCENARIOS)
def test_scheduled_scenarios_round_count(round_specs, expected_shape):
    """One group per RoundSpec, with strictly increasing 0-based round_index."""
    graph = _fc_graph(NODES)
    proto = Protocol(schedule=round_specs, max_rounds=1)
    grouped = schedule_by_round(proto, graph)

    # Round count equals the number of RoundSpecs in the schedule.
    assert len(grouped) == len(round_specs)
    # Each bucket holds only steps whose round_index matches its position.
    for i, round_steps in enumerate(grouped):
        assert all(s.round_index == i for s in round_steps)
    # Flattened grouping equals the flat plan.
    flat = [s for r in grouped for s in r]
    assert _shape(flat) == expected_shape


@pytest.mark.parametrize("round_specs, expected_shape", _SCENARIOS)
def test_scheduled_scenarios_step_invariants(round_specs, expected_shape):
    """Every step is well-formed: sequential => 1 active, simultaneous => >=1."""
    graph = _fc_graph(NODES)
    proto = Protocol(schedule=round_specs, max_rounds=1)
    plan = schedule(proto, graph)

    assert plan, "a scheduled plan must emit at least one step"
    for step in plan:
        assert step.active, "every step activates at least one node"
        if step.mode == "sequential":
            assert len(step.active) == 1
        else:
            assert step.mode == "simultaneous"
            assert len(step.active) >= 1
        # Active ids are drawn from the declared universe.
        assert set(step.active).issubset(set(NODES))


# ---------------------------------------------------------------------------
# Focused assertions on individual scenarios
# ---------------------------------------------------------------------------


def test_two_rounds_reorder_same_participants():
    """Different fixed orders over the same participants reorder per round."""
    graph = _fc_graph(NODES)
    proto = Protocol(
        schedule=[
            RoundSpec(participants=["alice", "bob"], order=["alice", "bob"]),
            RoundSpec(participants=["alice", "bob"], order=["bob", "alice"]),
        ],
        max_rounds=1,
    )
    grouped = schedule_by_round(proto, graph)

    assert [s.active[0] for s in grouped[0]] == ["alice", "bob"]
    assert [s.active[0] for s in grouped[1]] == ["bob", "alice"]


def test_empty_participants_defaults_to_all_nodes():
    """A RoundSpec with empty participants activates the whole universe."""
    graph = _fc_graph(NODES)
    proto = Protocol(
        schedule=[RoundSpec(mechanism="simultaneous", participants=[])],
        max_rounds=1,
    )
    plan = schedule(proto, graph)
    assert _shape(plan) == [(0, "simultaneous", tuple(NODES))]


def test_fixed_order_falls_back_to_participants_when_order_empty():
    """When order is empty, a fixed sequential round uses participant order."""
    graph = _fc_graph(NODES)
    proto = Protocol(
        schedule=[
            RoundSpec(
                mechanism="sequential",
                ordering="fixed",
                participants=["bob", "alice"],
                order=[],
            )
        ],
        max_rounds=1,
    )
    plan = schedule(proto, graph)
    assert [s.active[0] for s in plan] == ["bob", "alice"]


def test_schedule_takes_precedence_over_max_rounds():
    """Round count follows the schedule length, not max_rounds."""
    graph = _fc_graph(NODES)
    proto = Protocol(
        schedule=[
            RoundSpec(participants=["moderator"]),
            RoundSpec(participants=["alice"]),
            RoundSpec(participants=["bob"]),
        ],
        # max_rounds deliberately differs from the schedule length.
        max_rounds=1,
    )
    grouped = schedule_by_round(proto, graph)
    assert len(grouped) == 3


def test_scheduled_round_rejects_unknown_participant():
    """A participant not present in the graph is rejected at schedule time."""
    graph = _fc_graph(NODES)
    proto = Protocol(
        schedule=[RoundSpec(participants=["ghost"])],
        max_rounds=1,
    )
    with pytest.raises(ValueError):
        schedule(proto, graph)
