"""Property test for scheduler participant containment (Correctness Property 6).

This module generates random *valid* per-round schedules over a random node set
and asserts that, for the output of ``schedule_by_round``, every round group's
active node ids are contained in that round's *effective* participant set: the
``RoundSpec.participants`` when non-empty, else all graph nodes. It exercises
only the scheduler (``mad.engine.protocol``) and the graph
(``mad.engine.graph``); no model calls are involved.

**Property 6: Participant containment**
A round's active nodes are a subset of that round's declared (or default)
participants:
``∀ i. nodes(plan[i]) ⊆ (schedule[i].participants = ∅ ? allNodes : schedule[i].participants)``.

**Validates: Requirements 3.3, 3.4**
"""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from mad.engine import DebateGraph, schedule_by_round
from mad.taxonomy.schema import Protocol, RoundSpec


# ---------------------------------------------------------------------------
# Generators
# ---------------------------------------------------------------------------

# Node ids are simple, distinct identifiers; a small universe keeps the search
# space focused on the scheduling logic rather than on string generation.
_NODE_IDS = st.text(
    alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=4
)


@st.composite
def _node_sets(draw: st.DrawFn) -> list[str]:
    """A non-empty list of distinct node ids (the graph's participant universe)."""
    ids = draw(st.lists(_NODE_IDS, min_size=1, max_size=6, unique=True))
    return ids


@st.composite
def _round_spec(draw: st.DrawFn, node_ids: list[str]) -> RoundSpec:
    """A valid :class:`RoundSpec` whose refs are drawn only from ``node_ids``.

    ``participants`` is either empty (meaning "all nodes") or a non-empty subset
    of ``node_ids``. ``order``, when present, is a permutation of a subset of the
    round's effective participant universe, so every id is a real graph node and
    the spec is schedulable. ``ordering`` is ``fixed`` or ``randomized``;
    ``mechanism`` is ``sequential`` or ``simultaneous``.
    """
    mechanism = draw(st.sampled_from(["sequential", "simultaneous"]))
    ordering = draw(st.sampled_from(["fixed", "randomized"]))

    # participants: empty (=> all nodes) or a non-empty subset.
    use_all = draw(st.booleans())
    if use_all:
        participants: list[str] = []
        effective = list(node_ids)
    else:
        participants = draw(
            st.lists(
                st.sampled_from(node_ids),
                min_size=1,
                max_size=len(node_ids),
                unique=True,
            )
        )
        effective = list(participants)

    # order: only meaningful for fixed ordering; must be a subset/permutation of
    # the effective participant universe so the spec stays valid.
    order: list[str] = []
    if ordering == "fixed" and draw(st.booleans()):
        order = draw(
            st.lists(
                st.sampled_from(effective),
                min_size=1,
                max_size=len(effective),
                unique=True,
            )
        )

    return RoundSpec(
        mechanism=mechanism,
        ordering=ordering,
        participants=participants,
        order=order,
    )


@st.composite
def _protocol_and_graph(draw: st.DrawFn) -> tuple[Protocol, DebateGraph, int]:
    """A fully-connected graph plus a Protocol carrying a non-empty schedule.

    Returns the protocol, its graph, and a seed for the scheduler's randomized
    ordering so the generated plan is reproducible within a single example.
    """
    node_ids = draw(_node_sets())
    n_rounds = draw(st.integers(min_value=1, max_value=5))
    specs = [draw(_round_spec(node_ids)) for _ in range(n_rounds)]
    seed = draw(st.integers(min_value=0, max_value=2**31 - 1))

    protocol = Protocol(schedule=specs)
    arcs = [(u, v) for u in node_ids for v in node_ids if u != v]
    graph = DebateGraph(node_ids, arcs)
    return protocol, graph, seed


# ---------------------------------------------------------------------------
# Property 6: Participant containment
# ---------------------------------------------------------------------------


@settings(max_examples=200)
@given(_protocol_and_graph())
def test_participant_containment(case: tuple[Protocol, DebateGraph, int]) -> None:
    """Each round group's active ids are a subset of its effective participants.

    For every round group ``i``, the union of active node ids across all its
    steps must be contained in that round's effective participant set — the
    ``RoundSpec.participants`` when non-empty (Requirement 3.3), else all graph
    nodes (Requirement 3.4).

    **Validates: Requirements 3.3, 3.4**
    """
    protocol, graph, seed = case

    grouped = schedule_by_round(protocol, graph, seed=seed)
    all_nodes = set(graph.nodes())
    specs = protocol.schedule or []

    # One group per RoundSpec (Property 2), so indices line up.
    assert len(grouped) == len(specs)

    for i, (group, spec) in enumerate(zip(grouped, specs)):
        effective = set(spec.participants) if spec.participants else all_nodes

        active_ids = {node_id for step in group for node_id in step.active}
        assert active_ids <= effective, (
            f"round group {i} active ids {sorted(active_ids)} are not a subset "
            f"of the effective participant set {sorted(effective)}"
        )
