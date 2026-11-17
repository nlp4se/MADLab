"""Property-based test for the scheduler's backward-compatibility identity.

**Property 1: Backward compatibility (identity)**
**Validates: Requirements 2.1, 2.2**

Design statement (design.md Property 1):

    For every valid ``Protocol p`` with ``p.schedule is None``,
    ``schedule_by_round(p, graph, seed)`` equals the pre-feature output exactly:
    ``∀ p, graph, seed. p.schedule = null ⟹ scheduleNew(p) = scheduleOld(p)``.

There is no separate legacy scheduler module to diff against, so this test pins
the uniform path two independent ways and requires both to agree with the new
scheduler on randomly generated ``schedule=None`` protocols:

1.  A hand-rolled *reference* implementation of the uniform rules
    (``_legacy_*``) built inside this test from the documented
    mechanism/ordering/order/max_rounds/phases semantics. The new
    ``schedule`` / ``schedule_by_round`` output must equal it exactly
    (participant set, ordering, per-round assignment, and step mode).
2.  A pair of protocols differing **only** by ``schedule`` being explicitly
    ``None`` versus absent from the constructor; both must produce identical
    plans, confirming the additive field does not perturb the uniform path.

Generators intelligently constrain to the uniform input space: random node
sets, varied ``mechanism`` (sequential / simultaneous / hybrid),
``ordering`` (fixed / randomized — never ``coordinator``, which raises
``UnderDevelopment``), ``order`` (a subset/permutation of the nodes for the
fixed path), ``max_rounds``, and ``phases`` (for hybrid). Randomized ordering is
always scheduled with a fixed seed so both sides are deterministic.

Uses ``hypothesis`` (the backend's standard PBT tool).
"""

from __future__ import annotations

import random
from typing import Optional

from hypothesis import given, settings
from hypothesis import strategies as st

from mad.engine import (
    ActivationStep,
    DebateGraph,
    schedule,
    schedule_by_round,
)
from mad.taxonomy.schema import Phase, Protocol


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

# A small, fixed universe of node-id candidates keeps generated configs cheap
# while still exercising ordering/subset/permutation logic. Ids are simple
# identifiers so they double as valid participant node ids and graph nodes.
_NODE_POOL = ["alice", "bob", "carol", "dave", "erin", "frank"]

# A fixed seed used for every scheduled call so the randomized path is
# deterministic on both the reference and the real scheduler.
_SEED = 20240521


def _fc_graph(node_ids: list[str]) -> DebateGraph:
    """A fully-connected DebateGraph over ``node_ids`` (declaration order kept)."""
    arcs = [(u, v) for u in node_ids for v in node_ids if u != v]
    return DebateGraph(node_ids, arcs)


# ---------------------------------------------------------------------------
# Reference (legacy) uniform scheduler — pins the pre-feature behaviour.
#
# Mirrors the documented uniform rules independently of protocol.py so an
# accidental behavioural change in the real scheduler is caught as a diff.
# ---------------------------------------------------------------------------


def _legacy_sequential(
    protocol: Protocol, node_ids: list[str], seed: Optional[int]
) -> list[ActivationStep]:
    if protocol.ordering == "fixed":
        base_order = list(protocol.order) if protocol.order else list(node_ids)
        plan: list[ActivationStep] = []
        for r in range(protocol.max_rounds):
            for node_id in base_order:
                plan.append(ActivationStep(r, (node_id,), "sequential"))
        return plan

    # "randomized": one RNG seeded once, each round shuffled independently.
    rng = random.Random(seed)
    plan = []
    for r in range(protocol.max_rounds):
        round_order = list(node_ids)
        rng.shuffle(round_order)
        for node_id in round_order:
            plan.append(ActivationStep(r, (node_id,), "sequential"))
    return plan


def _legacy_simultaneous(
    protocol: Protocol, node_ids: list[str]
) -> list[ActivationStep]:
    active = tuple(node_ids)
    return [
        ActivationStep(r, active, "simultaneous")
        for r in range(protocol.max_rounds)
    ]


def _legacy_hybrid(
    protocol: Protocol, node_ids: list[str]
) -> list[ActivationStep]:
    plan: list[ActivationStep] = []
    for r in range(protocol.max_rounds):
        for phase in protocol.phases or []:
            participants = (
                list(phase.participants) if phase.participants else list(node_ids)
            )
            if phase.mechanism == "sequential":
                for node_id in participants:
                    plan.append(ActivationStep(r, (node_id,), "sequential"))
            else:  # "simultaneous"
                plan.append(ActivationStep(r, tuple(participants), "simultaneous"))
    return plan


def _legacy_schedule(
    protocol: Protocol, node_ids: list[str], seed: Optional[int]
) -> list[ActivationStep]:
    """The pinned pre-feature uniform plan for a ``schedule=None`` protocol."""
    if protocol.mechanism == "sequential":
        return _legacy_sequential(protocol, node_ids, seed)
    if protocol.mechanism == "simultaneous":
        return _legacy_simultaneous(protocol, node_ids)
    return _legacy_hybrid(protocol, node_ids)


def _shape(plan: list[ActivationStep]):
    """Compact comparable view of a plan: (round_index, mode, active-tuple)."""
    return [(s.round_index, s.mode, s.active) for s in plan]


# ---------------------------------------------------------------------------
# Strategies — generate valid uniform (schedule=None) protocols.
# ---------------------------------------------------------------------------


@st.composite
def _nodes(draw) -> list[str]:
    """A non-empty list of distinct node ids drawn from the pool, order kept."""
    size = draw(st.integers(min_value=1, max_value=len(_NODE_POOL)))
    # A permutation subset of the pool keeps ids unique and varies declaration
    # order (so order-fallback behaviour is exercised).
    pool = draw(st.permutations(_NODE_POOL))
    return list(pool[:size])


@st.composite
def _uniform_protocol(draw, node_ids: list[str]) -> Protocol:
    """A valid uniform ``Protocol`` (``schedule=None``) over ``node_ids``.

    Covers sequential (fixed / randomized), simultaneous, and hybrid. Never
    emits ``coordinator`` ordering (it raises ``UnderDevelopment``). ``order``,
    when used, is a subset/permutation of ``node_ids`` so the fixed path is
    valid.
    """
    max_rounds = draw(st.integers(min_value=1, max_value=4))
    mechanism = draw(st.sampled_from(["sequential", "simultaneous", "hybrid"]))

    if mechanism == "sequential":
        ordering = draw(st.sampled_from(["fixed", "randomized"]))
        order: list[str] = []
        if ordering == "fixed":
            # Either empty (fall back to declaration order) or a
            # subset/permutation of the nodes.
            use_order = draw(st.booleans())
            if use_order:
                k = draw(st.integers(min_value=1, max_value=len(node_ids)))
                perm = draw(st.permutations(node_ids))
                order = list(perm[:k])
        return Protocol(
            mechanism="sequential",
            ordering=ordering,
            order=order,
            max_rounds=max_rounds,
        )

    if mechanism == "simultaneous":
        return Protocol(mechanism="simultaneous", max_rounds=max_rounds)

    # hybrid — one or more phases, each sequential/simultaneous with an optional
    # participant subset (empty = all nodes).
    n_phases = draw(st.integers(min_value=1, max_value=3))
    phases: list[Phase] = []
    for _ in range(n_phases):
        pmech = draw(st.sampled_from(["sequential", "simultaneous"]))
        use_subset = draw(st.booleans())
        if use_subset:
            k = draw(st.integers(min_value=1, max_value=len(node_ids)))
            perm = draw(st.permutations(node_ids))
            participants = list(perm[:k])
        else:
            participants = []
        phases.append(Phase(mechanism=pmech, participants=participants))
    return Protocol(mechanism="hybrid", max_rounds=max_rounds, phases=phases)


@st.composite
def _nodes_and_protocol(draw):
    node_ids = draw(_nodes())
    protocol = draw(_uniform_protocol(node_ids))
    return node_ids, protocol


# ---------------------------------------------------------------------------
# Property 1: backward-compatibility identity
# ---------------------------------------------------------------------------


@settings(max_examples=200)
@given(_nodes_and_protocol())
def test_uniform_schedule_matches_legacy_reference(case):
    """``schedule`` (flat) equals the pinned legacy uniform plan exactly."""
    node_ids, protocol = case
    assert protocol.schedule is None  # precondition of the property

    graph = _fc_graph(node_ids)
    produced = schedule(protocol, graph, seed=_SEED)
    expected = _legacy_schedule(protocol, node_ids, _SEED)

    assert _shape(produced) == _shape(expected)


@settings(max_examples=200)
@given(_nodes_and_protocol())
def test_uniform_schedule_by_round_matches_legacy_reference(case):
    """``schedule_by_round`` equals the legacy plan grouped by ``round_index``.

    Asserts the per-round assignment (Req 2.1): group count equals
    ``max_rounds`` and every step lands in the bucket matching its round index.
    """
    node_ids, protocol = case
    assert protocol.schedule is None

    graph = _fc_graph(node_ids)
    grouped = schedule_by_round(protocol, graph, seed=_SEED)
    expected_flat = _legacy_schedule(protocol, node_ids, _SEED)

    # One bucket per uniform round.
    assert len(grouped) == protocol.max_rounds
    # Each step is in the bucket indexed by its own round_index.
    for i, round_steps in enumerate(grouped):
        assert all(s.round_index == i for s in round_steps)
    # Flattened grouping reproduces the legacy plan exactly.
    flat = [s for bucket in grouped for s in bucket]
    assert _shape(flat) == _shape(expected_flat)


@settings(max_examples=200)
@given(_nodes_and_protocol())
def test_schedule_none_equals_schedule_absent(case):
    """A protocol with ``schedule=None`` equals one where ``schedule`` is absent.

    Differing *only* by the new field being explicitly ``None`` versus omitted
    at construction must yield byte-identical plans (both the flat and the
    grouped shape), proving the additive field does not perturb the uniform
    path (Req 2.1, 2.2).
    """
    node_ids, protocol_none = case
    graph = _fc_graph(node_ids)

    # Rebuild the same protocol without ever mentioning `schedule`, by dumping
    # and dropping the key, then re-validating.
    data = protocol_none.model_dump()
    data.pop("schedule", None)
    data.pop("stop", None)
    protocol_absent = Protocol.model_validate(data)

    assert protocol_none.schedule is None
    assert protocol_absent.schedule is None

    assert _shape(schedule(protocol_none, graph, seed=_SEED)) == _shape(
        schedule(protocol_absent, graph, seed=_SEED)
    )
    by_round_none = schedule_by_round(protocol_none, graph, seed=_SEED)
    by_round_absent = schedule_by_round(protocol_absent, graph, seed=_SEED)
    assert [_shape(r) for r in by_round_none] == [
        _shape(r) for r in by_round_absent
    ]
