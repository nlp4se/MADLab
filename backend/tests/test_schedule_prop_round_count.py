"""Property-based test for the scheduled-path round count (design Property 2).

**Property 2: Round count matches the schedule**

When a schedule is set, the derived plan has exactly one round group per
``RoundSpec``:

    ∀ p. p.schedule ≠ null  ⟹  len(schedule_by_round(p, g)) = len(p.schedule)

The strategy generates random *valid* schedules — 1..N ``RoundSpec``s drawn
from a random participant node set — building each spec so its ``participants``
and ``order`` reference only existing node ids (so the scheduler's reference
validation passes and the generated config is meaningful). It then asserts the
grouping produced by :func:`schedule_by_round` has length equal to the number
of ``RoundSpec``s, independent of each round's mechanism, ordering, or subset.

The companion ``test_engine_protocol.py`` holds the example-based scheduler
unit tests; this file is isolated to the single property to avoid write
conflicts.

**Validates: Requirements 3.1**
"""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from mad.engine import DebateGraph, schedule_by_round
from mad.taxonomy.schema import Protocol, RoundSpec


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _fc_graph(node_ids: list[str]) -> DebateGraph:
    """A fully-connected DebateGraph over ``node_ids``."""
    arcs = [(u, v) for u in node_ids for v in node_ids if u != v]
    return DebateGraph(node_ids, arcs)


# Candidate participant pool. Schedules draw their node set from this pool and
# every RoundSpec references only ids inside the drawn set, keeping configs
# valid against the scheduler's reference checks.
_POOL = [f"n{i}" for i in range(6)]


# ---------------------------------------------------------------------------
# Strategies
# ---------------------------------------------------------------------------


@st.composite
def _schedules(draw):
    """Draw ``(node_ids, schedule)`` for a random valid non-empty schedule.

    - ``node_ids``: a non-empty subset of the pool, in a shuffled declaration
      order (so ordering/declaration-order fallbacks are exercised too).
    - ``schedule``: 1..N ``RoundSpec``s. Each spec picks a (possibly empty)
      participant subset; ``participants`` is drawn from ``node_ids`` and, when
      an explicit ``order`` is used, it is a permutation of the effective
      participant set so it stays a valid subset. ``mechanism`` / ``ordering``
      vary freely since the round count must hold regardless.
    """
    node_ids = draw(
        st.lists(st.sampled_from(_POOL), min_size=1, max_size=len(_POOL), unique=True)
    )
    node_ids = list(draw(st.permutations(node_ids)))

    n_rounds = draw(st.integers(min_value=1, max_value=5))
    schedule = []
    for _ in range(n_rounds):
        mechanism = draw(st.sampled_from(["sequential", "simultaneous"]))
        ordering = draw(st.sampled_from(["fixed", "randomized"]))
        # Empty participants == all nodes; otherwise a non-empty subset.
        participants = draw(
            st.lists(
                st.sampled_from(node_ids), max_size=len(node_ids), unique=True
            )
        )
        effective = participants if participants else node_ids
        # For a fixed round we may optionally pin an explicit order; keep it a
        # permutation of the effective set so it stays a valid subset.
        use_order = ordering == "fixed" and draw(st.booleans())
        order = list(draw(st.permutations(effective))) if use_order else []
        schedule.append(
            RoundSpec(
                mechanism=mechanism,
                ordering=ordering,
                participants=list(participants),
                order=order,
            )
        )
    return node_ids, schedule


# ---------------------------------------------------------------------------
# Property 2
# ---------------------------------------------------------------------------


@settings(max_examples=200)
@given(_schedules(), st.integers(min_value=1, max_value=12), st.integers())
def test_round_count_matches_schedule_length(case, max_rounds, seed):
    """len(schedule_by_round) == len(schedule) for any valid scheduled protocol.

    ``max_rounds`` is varied independently to confirm the scheduled grouping
    ignores it (the uniform path uses ``max_rounds``; the scheduled path uses
    the schedule length). The ``seed`` exercises randomized ordering without
    affecting the group count.
    """
    node_ids, sched = case
    protocol = Protocol(max_rounds=max_rounds, schedule=sched)
    graph = _fc_graph(node_ids)

    grouped = schedule_by_round(protocol, graph, seed=seed)

    assert len(grouped) == len(protocol.schedule)
    # Every round group's steps carry that group's index (sanity guard that the
    # length equality is not a coincidence of empty grouping).
    for i, round_steps in enumerate(grouped):
        for step in round_steps:
            assert step.round_index == i
