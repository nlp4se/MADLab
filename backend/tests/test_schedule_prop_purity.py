"""Property-based test for scheduler purity.

**Property 9: Purity**
**Validates: Requirements 6.1, 6.2**

Design statement (design.md Property 9):

    ``schedule`` / ``schedule_by_round`` perform no model calls and do not
    mutate ``protocol``, ``graph``, or ``nodes``.

Requirement 6 acceptance criteria:

    6.1  WHEN ``schedule`` or ``schedule_by_round`` executes, THE Scheduler
         SHALL perform zero model-provider invocations.
    6.2  WHEN ``schedule`` or ``schedule_by_round`` executes, THE Scheduler
         SHALL return results without modifying any field, element, or nested
         attribute of the ``protocol``, ``graph``, or ``nodes`` inputs, such
         that each input is equal before and after execution.

The pure scheduler involves no model provider at all — there is nothing to
inject or mock. Purity w.r.t. model calls (6.1) is therefore demonstrated
structurally: the ``mad.engine.protocol`` module imports and the scheduler runs
with **no** model client present in its dependency graph (asserted once below).
The substantive, per-example invariant is the no-mutation property (6.2): for
every generated valid config we snapshot each input *before* the call and
assert deep equality *after*:

* ``protocol`` — compared via ``model_dump()`` (pydantic deep dict), which
  captures every field / element / nested attribute including the new
  ``schedule`` / ``stop`` sub-models.
* ``nodes`` — the caller-supplied participant id list, compared by value.
* ``graph`` — compared by its observable value: node set (declaration order)
  and directed-arc set.

Both ``schedule`` and ``schedule_by_round`` are exercised against the same
pre-call snapshots so a mutation by either function is caught.

Generators intelligently cover the whole scheduler input space:

* **uniform** configs (``schedule=None``) — sequential (fixed / randomized),
  simultaneous, and hybrid (multi-phase, optional participant subsets);
* **scheduled** configs (``schedule`` a non-empty list of ``RoundSpec``) —
  per-round mechanism (sequential / simultaneous), ordering (fixed with an
  optional explicit ``order`` subset/permutation, or randomized), and optional
  participant subsets.

Coordinator ordering is never generated (it raises ``UnderDevelopment`` and is
not part of this static scheduler). Randomized ordering is always scheduled
with a fixed seed so the calls are deterministic. Only existing node ids are
referenced. Generator style mirrors ``tests/test_schedule_prop_identity.py``.

Uses ``hypothesis`` (the backend's standard PBT tool).
"""

from __future__ import annotations

import inspect

from hypothesis import given, settings
from hypothesis import strategies as st

from mad.engine import DebateGraph, schedule, schedule_by_round
from mad.taxonomy.schema import Phase, Protocol, RoundSpec


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

# A small, fixed universe of node-id candidates keeps generated configs cheap
# while still exercising ordering/subset/permutation logic. Ids double as valid
# participant node ids and graph nodes.
_NODE_POOL = ["alice", "bob", "carol", "dave", "erin", "frank"]

# A fixed seed used for every scheduled call so the randomized path is
# deterministic (purity must not depend on seed, but determinism keeps the
# test reproducible).
_SEED = 20240521


def _fc_graph(node_ids: list[str]) -> DebateGraph:
    """A fully-connected DebateGraph over ``node_ids`` (declaration order kept)."""
    arcs = [(u, v) for u in node_ids for v in node_ids if u != v]
    return DebateGraph(node_ids, arcs)


def _graph_snapshot(graph: DebateGraph):
    """Observable value of a graph: node list + directed-arc *set*.

    Node order is significant to the scheduler (declaration order), so it is
    captured as a list. Arcs are captured as a set because insertion order is
    not part of the scheduler's contract and set equality still detects any
    added/removed arc (a mutation).
    """
    return (list(graph.nodes()), set(graph.edges()))


# ---------------------------------------------------------------------------
# Strategies
# ---------------------------------------------------------------------------


@st.composite
def _nodes(draw) -> list[str]:
    """A non-empty list of distinct node ids drawn from the pool, order kept."""
    size = draw(st.integers(min_value=1, max_value=len(_NODE_POOL)))
    pool = draw(st.permutations(_NODE_POOL))
    return list(pool[:size])


@st.composite
def _uniform_protocol(draw, node_ids: list[str]) -> Protocol:
    """A valid uniform ``Protocol`` (``schedule=None``) over ``node_ids``.

    Covers sequential (fixed / randomized), simultaneous, and hybrid. Never
    emits ``coordinator`` ordering. ``order`` / phase participants, when used,
    are subsets/permutations of ``node_ids`` so the config is valid.
    """
    max_rounds = draw(st.integers(min_value=1, max_value=4))
    mechanism = draw(st.sampled_from(["sequential", "simultaneous", "hybrid"]))

    if mechanism == "sequential":
        ordering = draw(st.sampled_from(["fixed", "randomized"]))
        order: list[str] = []
        if ordering == "fixed" and draw(st.booleans()):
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
        if draw(st.booleans()):
            k = draw(st.integers(min_value=1, max_value=len(node_ids)))
            perm = draw(st.permutations(node_ids))
            participants = list(perm[:k])
        else:
            participants = []
        phases.append(Phase(mechanism=pmech, participants=participants))
    return Protocol(mechanism="hybrid", max_rounds=max_rounds, phases=phases)


@st.composite
def _round_spec(draw, node_ids: list[str]) -> RoundSpec:
    """A valid ``RoundSpec`` over ``node_ids``.

    Participants are either all nodes (empty list) or a subset/permutation.
    ``fixed`` ordering may carry an explicit ``order`` that is a
    subset/permutation of the round's effective participant set; ``randomized``
    carries no ``order``.
    """
    if draw(st.booleans()):
        k = draw(st.integers(min_value=1, max_value=len(node_ids)))
        perm = draw(st.permutations(node_ids))
        participants = list(perm[:k])
    else:
        participants = []

    effective = participants if participants else node_ids

    mechanism = draw(st.sampled_from(["sequential", "simultaneous"]))
    ordering = draw(st.sampled_from(["fixed", "randomized"]))
    order: list[str] = []
    if ordering == "fixed" and draw(st.booleans()):
        k = draw(st.integers(min_value=1, max_value=len(effective)))
        perm = draw(st.permutations(effective))
        order = list(perm[:k])

    return RoundSpec(
        mechanism=mechanism,
        ordering=ordering,
        participants=participants,
        order=order,
    )


@st.composite
def _scheduled_protocol(draw, node_ids: list[str]) -> Protocol:
    """A valid ``Protocol`` with a non-empty ``schedule`` over ``node_ids``."""
    n_rounds = draw(st.integers(min_value=1, max_value=4))
    stages = [draw(_round_spec(node_ids)) for _ in range(n_rounds)]
    return Protocol(max_rounds=max(n_rounds, 1), schedule=stages)


@st.composite
def _nodes_and_protocol(draw):
    """Either a uniform or a scheduled config, over a shared node set."""
    node_ids = draw(_nodes())
    if draw(st.booleans()):
        protocol = draw(_uniform_protocol(node_ids))
    else:
        protocol = draw(_scheduled_protocol(node_ids))
    return node_ids, protocol


# ---------------------------------------------------------------------------
# Property 9: purity — no model calls (structural) + no mutation (per example)
# ---------------------------------------------------------------------------


def test_scheduler_module_imports_without_a_model_client():
    """Req 6.1 (structural): the pure scheduler has no model-provider dependency.

    The scheduler performs zero model-provider invocations because its *own*
    module declares no dependency on a model client. The sibling orchestrator
    legitimately imports ``mad.providers.*``, and because both live in the
    ``mad.engine`` package, importing the package drags the provider in via the
    orchestrator — a package-level coupling, not the scheduler's.

    So rather than observe ``sys.modules`` (polluted by the orchestrator and by
    other test modules), this inspects the scheduler source file's *top-level
    imports* directly via the AST: none may name a model-provider module
    (``mad.providers``). With no provider in the scheduler module's own import
    graph there is nothing to invoke, so "zero model calls" holds by
    construction.
    """
    import ast

    import mad.engine.protocol as protocol_mod

    # The scheduler's public surface is present and callable.
    assert callable(protocol_mod.schedule)
    assert callable(protocol_mod.schedule_by_round)

    # Parse the scheduler module's own source and collect every module named by
    # a top-level (or nested) import statement.
    source = inspect.getsource(protocol_mod)
    tree = ast.parse(source)

    imported_modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_modules.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_modules.add(node.module)

    offenders = sorted(
        name
        for name in imported_modules
        if name == "mad.providers" or name.startswith("mad.providers.")
    )
    assert offenders == [], (
        "the pure scheduler module must not import any model-provider module; "
        f"found: {offenders}"
    )

    # And concretely: the imports it *does* declare are the pure ones only
    # (graph, errors, schema, stdlib/typing) — no model client sneaks in.
    assert "mad.engine.graph" in imported_modules
    assert "mad.taxonomy.schema" in imported_modules


@settings(max_examples=300)
@given(_nodes_and_protocol())
def test_scheduler_does_not_mutate_its_inputs(case):
    """Req 6.2: ``protocol`` / ``graph`` / ``nodes`` are unchanged after scheduling.

    Snapshots each input before calling both ``schedule`` and
    ``schedule_by_round`` (sharing the same pre-call snapshots), then asserts
    deep equality afterwards:

    * ``protocol`` via ``model_dump()`` (captures every nested field/element);
    * ``nodes`` by value;
    * ``graph`` by its observable node list + arc set.
    """
    node_ids, protocol = case
    graph = _fc_graph(node_ids)

    # A caller-supplied nodes list (a copy, so we also prove the scheduler does
    # not retain/mutate the exact object the caller passes).
    nodes_arg = list(node_ids)

    protocol_before = protocol.model_dump()
    nodes_before = list(nodes_arg)
    graph_before = _graph_snapshot(graph)

    # Both entry points, against the same live inputs.
    schedule(protocol, graph, nodes_arg, seed=_SEED)
    schedule_by_round(protocol, graph, nodes_arg, seed=_SEED)

    assert protocol.model_dump() == protocol_before, "protocol was mutated"
    assert nodes_arg == nodes_before, "nodes list was mutated"
    assert _graph_snapshot(graph) == graph_before, "graph was mutated"


@settings(max_examples=300)
@given(_nodes_and_protocol())
def test_scheduler_does_not_mutate_inputs_with_default_nodes(case):
    """Req 6.2 variant: no mutation when ``nodes`` defaults to the graph's nodes.

    The default-nodes path (``nodes=None``) reads ``graph.nodes()`` internally;
    this guards against the scheduler mutating the graph's node list through
    that default resolution.
    """
    node_ids, protocol = case
    graph = _fc_graph(node_ids)

    protocol_before = protocol.model_dump()
    graph_before = _graph_snapshot(graph)

    schedule(protocol, graph, seed=_SEED)
    schedule_by_round(protocol, graph, seed=_SEED)

    assert protocol.model_dump() == protocol_before, "protocol was mutated"
    assert _graph_snapshot(graph) == graph_before, "graph was mutated"
