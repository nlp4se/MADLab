"""Property-based test for the orchestrator's early-stop floor.

**Property 7: Early-stop floor**
**Validates: Requirements 5.1**

Design statement (design.md Property 7):

    No early stop occurs before ``min_rounds``:
    ``∀ r. r + 1 < stop.min_rounds ⟹ ¬_should_stop_after_round(config, r, transcript)``.

This exercises the orchestrator's generalized early-termination hook,
:func:`mad.engine.orchestrator._should_stop_after_round`, in isolation (no
model calls): for any configured :class:`~mad.taxonomy.schema.StopCondition`
with ``min_rounds >= 2``, every round index ``r`` strictly below the floor
(``r + 1 < min_rounds``) must evaluate to ``False`` — the debate may not
finalize early — *regardless of the transcript content*.

To make the assertion meaningful the generated transcripts are deliberately
"stop-worthy": they carry debater messages that would otherwise trigger a stop
(a unanimous consensus vote under the ``consensus`` probe) plus an authority
(judge/moderator) message carrying an explicit ``finalize: true`` structured
signal (which would otherwise trigger the ``authority_finalize`` probe). If the
floor did not dominate, these transcripts would stop early; proving ``False``
below each round threshold confirms the floor wins over any content.

Configs are generated in both modes the evaluator supports:

* **scheduled** (``protocol.schedule`` a non-empty list of ``RoundSpec``), where
  the validator requires ``min_rounds <= len(schedule)``; and
* **uniform** (``protocol.schedule is None``), where the validator requires
  ``min_rounds <= max_rounds``.

``stop.mode`` is varied across ``never`` / ``consensus`` / ``authority_finalize``
since the floor is checked before the mode branch and must hold for all three.

Generator conventions mirror ``tests/test_schedule_prop_*.py``; transcript
construction mirrors ``tests/test_engine_orchestrator.py``.

Uses ``hypothesis`` (the backend's standard PBT tool).
"""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from mad.engine.orchestrator import _should_stop_after_round
from mad.engine.transcript import AgentMessage, Transcript
from mad.taxonomy.schema import (
    Agreement,
    ContentSpec,
    Format,
    Interaction,
    MADConfig,
    Participants,
    ParticipantNode,
    Protocol,
    RoundSpec,
    StopCondition,
)
from mad.taxonomy.templates import fully_connected_topology


# ---------------------------------------------------------------------------
# Generators
# ---------------------------------------------------------------------------

# A small pool of debater ids plus one authority (judge/moderator) id keeps the
# search space focused on the floor logic. The authority lets the generated
# transcript also satisfy the ``authority_finalize`` probe signal.
_DEBATER_POOL = ["a", "b", "c", "d"]
_AUTHORITY_ID = "auth"


@st.composite
def _debater_ids(draw: st.DrawFn) -> list[str]:
    """A non-empty list of distinct debater ids drawn from the pool."""
    ids = draw(
        st.lists(
            st.sampled_from(_DEBATER_POOL),
            min_size=1,
            max_size=len(_DEBATER_POOL),
            unique=True,
        )
    )
    return ids


@st.composite
def _config_and_floor(
    draw: st.DrawFn,
) -> tuple[MADConfig, int]:
    """Build a valid ``MADConfig`` with a ``StopCondition`` and return its floor.

    The config carries a ``consensus`` agreement (so the consensus probe is
    live) and a ``StopCondition`` with ``min_rounds >= 2`` (so there is at least
    one round index below the floor to exercise). The authority node carries the
    ``judge`` role so the ``authority_finalize`` probe has a deciding node to
    inspect.

    Returns ``(config, min_rounds)`` — the floor is ``min_rounds``.
    """
    debaters = draw(_debater_ids())
    mode = draw(st.sampled_from(["never", "consensus", "authority_finalize"]))

    # The authority node is always present so the transcript can carry its
    # finalize signal; it never participates as a debater output. ``judge`` is
    # the deciding role the authority_finalize probe inspects.
    nodes = [
        ParticipantNode(
            id=i, label=i.upper(), roles=["debater"], system_prompt=f"You are {i}."
        )
        for i in debaters
    ] + [
        ParticipantNode(
            id=_AUTHORITY_ID,
            label="AUTH",
            roles=["judge"],
            system_prompt="You are the authority.",
        )
    ]
    ids = [n.id for n in nodes]

    use_schedule = draw(st.booleans())
    if use_schedule:
        # Scheduled mode: the validator requires min_rounds <= len(schedule).
        n_stages = draw(st.integers(min_value=2, max_value=6))
        min_rounds = draw(st.integers(min_value=2, max_value=n_stages))
        # Every stage activates the debaters (empty participants == all nodes,
        # but we pin the debater subset so the authority stays out of rounds).
        stages = [
            RoundSpec(mechanism="sequential", participants=list(debaters))
            for _ in range(n_stages)
        ]
        protocol = Protocol(
            mechanism="sequential",
            max_rounds=n_stages,
            schedule=stages,
            stop=StopCondition(mode=mode, min_rounds=min_rounds),
        )
    else:
        # Uniform mode: the validator requires min_rounds <= max_rounds.
        max_rounds = draw(st.integers(min_value=2, max_value=6))
        min_rounds = draw(st.integers(min_value=2, max_value=max_rounds))
        protocol = Protocol(
            mechanism="sequential",
            max_rounds=max_rounds,
            ordering="fixed",
            order=list(debaters),
            stop=StopCondition(mode=mode, min_rounds=min_rounds),
        )

    config = MADConfig(
        name="early-stop-floor",
        participants=Participants(nodes=nodes),
        interaction=Interaction(
            topology=fully_connected_topology(ids),
            protocol=protocol,
            format=Format(content=ContentSpec(strategy="verbatim")),
        ),
        agreement=Agreement(authority="collective", resolution="consensus"),
    )
    return config, min_rounds


def _stop_worthy_transcript(
    config: MADConfig, round_index: int
) -> Transcript:
    """A transcript whose latest round would otherwise trigger an early stop.

    The round's debaters all emit the same vote (``"yes"``) so the consensus
    probe would resolve confidently, and the authority node emits a message with
    a structured ``finalize: true`` signal so the authority-finalize probe would
    also fire. Only the floor should prevent a stop for a pre-floor round.
    """
    debaters = [n.id for n in config.participants.nodes if "debater" in n.roles]
    transcript = Transcript(config_id=config.id, config_name=config.name)
    transcript.rounds = round_index
    for node_id in debaters:
        transcript.add_message(
            AgentMessage(
                node_id=node_id,
                round_index=round_index,
                content="yes",
                role="debater",
                structured={"vote": "yes"},
            )
        )
    # Authority finalize signal (would satisfy the authority_finalize probe).
    transcript.add_message(
        AgentMessage(
            node_id=_AUTHORITY_ID,
            round_index=round_index,
            content="Final decision: yes",
            role="judge",
            structured={"finalize": True},
        )
    )
    return transcript


# ---------------------------------------------------------------------------
# Property 7: Early-stop floor
# ---------------------------------------------------------------------------


@settings(max_examples=250)
@given(_config_and_floor())
def test_no_early_stop_before_min_rounds(case: tuple[MADConfig, int]) -> None:
    """For every round ``r`` with ``r + 1 < min_rounds``, the probe returns False.

    The generated transcript is deliberately stop-worthy (unanimous consensus
    vote plus an explicit authority finalize signal), so a stop would fire for
    any round at/above the floor. This asserts that *below* the floor the
    evaluator never stops, independent of ``stop.mode`` and of the
    (stop-worthy) transcript content.

    **Validates: Requirements 5.1**
    """
    config, min_rounds = case

    # All pre-floor round indices: r such that r + 1 < min_rounds, i.e.
    # r in {0, 1, ..., min_rounds - 2}. With min_rounds >= 2 this is non-empty.
    for round_index in range(min_rounds - 1):
        assert round_index + 1 < min_rounds  # precondition of the property.
        transcript = _stop_worthy_transcript(config, round_index)
        assert (
            _should_stop_after_round(config, round_index, transcript) is False
        ), (
            f"early stop fired at round {round_index} despite the floor "
            f"min_rounds={min_rounds} (mode={config.interaction.protocol.stop.mode})"
        )
