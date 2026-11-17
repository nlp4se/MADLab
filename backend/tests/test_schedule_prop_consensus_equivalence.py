"""Property-based test for consensus-default stop equivalence.

**Property 8: Consensus-default equivalence**
**Validates: Requirements 5.6**

Design statement (design.md Property 8):

    With no ``stop`` configured and ``resolution = consensus``, the generalized
    stop matches today's probe:
    ``stop = null ∧ agreement.resolution = "consensus"
      ⟹ _should_stop_after_round ≡ legacyConsensusStop``.

The generalized early-termination evaluator
:func:`mad.engine.orchestrator._should_stop_after_round` subsumes the old
consensus-only stop. This test pins that, for the *legacy* configuration shape
(``interaction.protocol.stop is None`` and ``agreement.resolution ==
"consensus"``), the new evaluator returns exactly what the pre-feature probe
returned on the same transcript.

Because there is no separate legacy module to diff against, the test rebuilds
the legacy consensus probe *as an oracle* from the same engine primitives the
orchestrator documents it used:

* resolve the latest round's debater outputs — honouring
  ``interaction.topology.exit_nodes`` via :func:`_debater_outputs` when set, and
  every latest-round output (projected with :func:`_message_to_output`)
  otherwise;
* with no outputs, do not stop;
* otherwise call :func:`resolve_agreement` and stop iff the result is not
  ``undecided``, swallowing any probe exception as "do not stop".

Generators intelligently constrain to the legacy input space: a small debater
node set, a consensus ``Agreement`` with either ``collective`` or ``hybrid``
authority, ``exit_nodes`` either unset or a non-empty subset of the debaters,
and a random multi-round transcript whose per-round votes range from unanimous
(a confident stop) to split (undecided), so both the stop and no-stop branches
are exercised.

Uses ``hypothesis`` (the backend's standard PBT tool).
"""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from mad.engine.agreement import resolve_agreement
from mad.engine.orchestrator import (
    _debater_outputs,
    _message_to_output,
    _should_stop_after_round,
)
from mad.engine.transcript import AgentMessage, Transcript
from mad.taxonomy.schema import (
    Agreement,
    Format,
    Interaction,
    MADConfig,
    Participants,
    ParticipantNode,
    Protocol,
    Topology,
)
from mad.taxonomy.templates import fully_connected_topology


# ---------------------------------------------------------------------------
# Legacy oracle — the pre-feature consensus probe, rebuilt from primitives.
#
# Mirrors the documented legacy behaviour (design.md Req 5.6 / orchestrator
# ``_consensus_probe``): resolve the latest round's debater outputs and stop iff
# the configured consensus agreement reaches a confident (not-undecided)
# decision. Built independently of ``_should_stop_after_round`` so a behavioural
# drift in the real evaluator surfaces as a mismatch.
# ---------------------------------------------------------------------------


def _legacy_consensus_stop(config: MADConfig, transcript: Transcript) -> bool:
    """The pinned pre-feature consensus early-stop decision for ``transcript``.

    Honours ``exit_nodes`` exactly as the legacy probe did and swallows any
    resolution exception as "do not stop".
    """
    if config.interaction.topology.exit_nodes is not None:
        outputs = _debater_outputs(transcript, config)
    else:
        outputs = [
            _message_to_output(m) for m in transcript.latest_round_outputs()
        ]
    if not outputs:
        return False
    try:
        result = resolve_agreement(config.agreement, outputs)
    except Exception:  # noqa: BLE001 - the legacy probe never aborts the loop.
        return False
    return not result.undecided


# ---------------------------------------------------------------------------
# Strategies — legacy-shaped configs (stop=None, consensus) + random transcript
# ---------------------------------------------------------------------------

# A small pool of debater ids keeps generated configs cheap while still
# exercising exit-node subsetting and multi-debater consensus.
_DEBATER_POOL = ["alice", "bob", "carol", "dave"]

# Candidate vote answers; a tiny alphabet so unanimity (a confident stop) and
# splits (undecided) both occur frequently across random draws.
_VOTES = ["F", "NF", "maybe"]


@st.composite
def _config_and_transcript(draw):
    """A legacy-shaped ``(config, round_index, transcript)`` triple.

    * ``config``: debaters-only, ``stop=None``, ``resolution="consensus"``,
      authority ``collective`` or ``hybrid`` (both exercise the consensus
      collective path), with ``exit_nodes`` either ``None`` or a non-empty
      subset of the debaters.
    * ``transcript``: one or more rounds of debater messages whose per-round
      votes range from unanimous to split.
    """
    n_debaters = draw(st.integers(min_value=1, max_value=len(_DEBATER_POOL)))
    ids = list(_DEBATER_POOL[:n_debaters])

    nodes = [
        ParticipantNode(
            id=i, label=i.upper(), roles=["debater"], system_prompt=f"You are {i}."
        )
        for i in ids
    ]

    # exit_nodes: None (legacy "all latest outputs") or a non-empty subset.
    use_exit = draw(st.booleans())
    if use_exit:
        exit_subset = draw(
            st.lists(st.sampled_from(ids), min_size=1, max_size=len(ids), unique=True)
        )
        topo = Topology(
            adaptability="static",
            structure="fully_connected",
            pattern=None,
            edges=fully_connected_topology(ids).edges,
            exit_nodes=sorted(set(exit_subset)),
        )
    else:
        topo = fully_connected_topology(ids)

    authority = draw(st.sampled_from(["collective", "hybrid"]))
    config = MADConfig(
        name="legacy-consensus",
        participants=Participants(nodes=nodes),
        interaction=Interaction(
            topology=topo,
            protocol=Protocol(
                mechanism="sequential",
                max_rounds=draw(st.integers(min_value=1, max_value=4)),
                ordering="fixed",
                order=ids,
                # The property's precondition: no StopCondition configured.
                stop=None,
            ),
            format=Format(),
        ),
        agreement=Agreement(authority=authority, resolution="consensus"),
    )
    assert config.interaction.protocol.stop is None
    assert config.agreement.resolution == "consensus"

    # Build a random multi-round transcript of debater turns. Each round draws a
    # structured {"answer": vote} per debater so some rounds are unanimous
    # (confident stop) and some split (undecided).
    n_rounds = draw(st.integers(min_value=1, max_value=3))
    transcript = Transcript(config_id=config.id, config_name=config.name)
    for r in range(n_rounds):
        for node_id in ids:
            vote = draw(st.sampled_from(_VOTES))
            transcript.add_message(
                AgentMessage(
                    node_id=node_id,
                    round_index=r,
                    content=vote,
                    role="debater",
                    structured={"answer": vote},
                )
            )

    # The round just executed is the last one that produced messages.
    round_index = n_rounds - 1
    return config, round_index, transcript


# ---------------------------------------------------------------------------
# Property 8: consensus-default equivalence
# ---------------------------------------------------------------------------


@settings(max_examples=300)
@given(_config_and_transcript())
def test_consensus_default_matches_legacy_probe(case):
    """``_should_stop_after_round`` equals the legacy consensus probe.

    For a legacy-shaped config (``stop=None`` and consensus resolution) over a
    random transcript, the generalized evaluator's decision must equal the
    rebuilt legacy probe's decision (Req 5.6).
    """
    config, round_index, transcript = case

    produced = _should_stop_after_round(config, round_index, transcript)
    expected = _legacy_consensus_stop(config, transcript)

    assert produced == expected
