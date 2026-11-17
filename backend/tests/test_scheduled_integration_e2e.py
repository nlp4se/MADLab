"""End-to-end integration test for the flexible per-round *schedule* (task 5.1).

This drives :func:`mad.engine.orchestrator.run_debate` over a single non-uniform
scheduled configuration with a deterministic, offline
:class:`~mad.providers.base.MockModelClient` wired through a
:class:`~mad.providers.registry.ProviderRegistry`. No network, no litellm — every
binding resolves to an injected mock, so the run is fully reproducible, and a
no-op ``sleep`` makes retry/backoff never actually wait.

The schedule under test mirrors the design's headline scenario
(design.md "Sequence Diagram: A Non-Uniform Run" / Requirement 4):

    stage 0  — moderator-style leader opens alone        (sequential, [mod])
    stage 1  — debaters argue one-at-a-time              (sequential, d1 -> d2)
    stage 2  — debaters rebut concurrently               (simultaneous, {d1, d2})
    stage 3  — terminal judge consortium                 (simultaneous, [j])

with ``stop = {mode: "consensus", min_rounds: 2}`` and ``hybrid`` /
``consensus`` agreement. ``hybrid`` is the authority that lets the *same* run
exercise both halves of Requirement 4.6 / 5.3 / 8.2 / 8.3 honestly:

* when the debaters reach consensus at a round ``>= min_rounds`` the
  ``consensus`` stop fires and the debate finalizes *before* the terminal judge
  stage (early stop); and
* when the debaters never agree, the full horizon runs, the terminal
  judges-only stage executes, the collective consensus step is inconclusive, and
  ``hybrid`` falls back to the deciding judge — so the final
  :class:`~mad.engine.agreement.AgreementResult` is produced by the judge stage.

Each test asserts one leg of that behaviour so a failure localizes cleanly.

Validates: Requirements 4.1, 4.4, 4.5, 4.6, 5.3, 8.2, 8.3
"""

from __future__ import annotations

from mad.engine.orchestrator import RetryPolicy, run_debate
from mad.engine.transcript import Transcript
from mad.providers.base import Message, MockModelClient, ModelResponse
from mad.providers.registry import ProviderConfig, ProviderRegistry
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
# Offline wiring helpers (mirrors tests/test_engine_orchestrator.py)
# ---------------------------------------------------------------------------


def _no_sleep(_seconds: float) -> None:
    """A no-op sleep so retry/backoff never actually waits during tests."""


def _registry(client) -> ProviderRegistry:
    """Registry whose single ``mock`` provider always resolves to ``client``."""
    return ProviderRegistry(
        providers=[ProviderConfig(id="mock", name="Mock", kind="mock", models=["m"])],
        client_factory=lambda _config: client,
    )


def _bind(config: MADConfig, provider_id: str = "mock") -> MADConfig:
    """Bind every node's base model to ``provider_id`` so resolution succeeds."""
    for node in config.participants.nodes:
        node.base_model.provider_id = provider_id
        if not node.base_model.model_key:
            node.base_model.model_key = "m"
    return config


def _system_text(messages: list[Message]) -> str:
    """Concatenate the system messages' content (for responder branching)."""
    return " ".join(m.content for m in messages if m.role == "system")


def _node_of(messages: list[Message]) -> str:
    """Recover the calling node id from its ``You are <id>.`` system prompt."""
    text = _system_text(messages)
    return text.split("You are ", 1)[1].split(".", 1)[0]


# ---------------------------------------------------------------------------
# The scheduled configuration under test
# ---------------------------------------------------------------------------

# Node ids used throughout. ``mod`` is a leader that also debates (so it speaks
# in the rounds, unlike a pure judge); ``d1``/``d2`` are debaters; ``j`` is the
# terminal judge (pure judge => it does not speak in the rounds, it decides at
# the agreement step).
_IDS = ["mod", "d1", "d2", "j"]


def _scheduled_config(min_rounds: int = 2) -> MADConfig:
    """Build the four-stage non-uniform scheduled config described in the module docstring.

    Each node's system prompt is ``"You are <id>."`` so a responder can tell the
    callers apart. Agreement is ``hybrid`` / ``consensus``: a confident
    debater consensus both drives the early stop probe and (when it never
    happens) escalates to the judge via the hybrid fallback.
    """
    nodes = [
        ParticipantNode(id="mod", label="Moderator", roles=["leader", "debater"],
                        system_prompt="You are mod."),
        ParticipantNode(id="d1", label="Debater 1", roles=["debater"],
                        system_prompt="You are d1."),
        ParticipantNode(id="d2", label="Debater 2", roles=["debater"],
                        system_prompt="You are d2."),
        ParticipantNode(id="j", label="Judge", roles=["judge"],
                        system_prompt="You are j."),
    ]
    config = MADConfig(
        name="Scheduled non-uniform debate",
        participants=Participants(nodes=nodes),
        interaction=Interaction(
            topology=fully_connected_topology(_IDS),
            protocol=Protocol(
                mechanism="sequential",
                max_rounds=4,
                schedule=[
                    RoundSpec(label="Moderator opening",
                              mechanism="sequential", participants=["mod"]),
                    RoundSpec(label="Opening arguments",
                              mechanism="sequential", order=["d1", "d2"]),
                    RoundSpec(label="Rebuttal", mechanism="simultaneous",
                              participants=["d1", "d2"], stop_hint=True),
                    RoundSpec(label="Judge consortium",
                              mechanism="simultaneous", participants=["j"]),
                ],
                stop=StopCondition(mode="consensus", min_rounds=min_rounds),
            ),
            format=Format(content=ContentSpec(strategy="verbatim")),
        ),
        agreement=Agreement(authority="hybrid", resolution="consensus"),
    )
    return _bind(config)


# ---------------------------------------------------------------------------
# Responders
# ---------------------------------------------------------------------------


def _agree_responder(messages, model, params, schema):
    """Every debater (and the opener) emits the same answer -> consensus reached."""
    if _node_of(messages) == "j":
        return "JUDGE-DECIDES"
    return "AGREE"


def _disagree_responder(messages, model, params, schema):
    """Debaters never agree (so the consensus stop never fires); the judge decides."""
    who = _node_of(messages)
    if who == "j":
        return "JUDGE-DECIDES"
    if who == "mod":
        return "opening remarks"
    return {"d1": "yes", "d2": "no"}[who]


class _SelectiveFailClient:
    """Mock client that always fails ``fail_node_id`` and agrees for everyone else.

    Lets us prove per-turn error isolation under a schedule: the failing agent's
    turn is recorded as a :class:`~mad.engine.transcript.TranscriptError` and
    skipped, while the surviving agents still drive the debate to completion.
    """

    def __init__(self, fail_node_id: str) -> None:
        self.fail_node_id = fail_node_id

    def complete(self, messages, model, params=None, response_schema=None):
        who = _node_of(messages)
        if who == self.fail_node_id:
            raise RuntimeError(f"transient failure for node '{who}'")
        if who == "j":
            return ModelResponse(text="JUDGE-DECIDES")
        return ModelResponse(text="AGREE")


# ---------------------------------------------------------------------------
# 1. Per-round transcript messages match the schedule (Req 4.1, 4.4, 4.5)
# ---------------------------------------------------------------------------


def test_scheduled_run_messages_match_the_schedule_when_full_horizon_runs():
    """With no early stop, the per-round transcript follows the schedule stages.

    Debaters disagree, so the full four-stage horizon runs and we can read every
    stage off the transcript:

    * stage 0 (round 0): the leader/moderator acts alone (Req 4.1);
    * stage 1 (round 1): the two debaters act one-at-a-time in ``order`` d1 -> d2
      (sequential, Req 4.4 earlier leg);
    * stage 2 (round 2): the two debaters act in a single simultaneous step
      (Req 4.4 later leg);
    * stage 3: the terminal stage lists only the judge; a pure judge does not
      speak in a round, so it produces no round turn (Req 4.5) and instead
      decides at the agreement step.
    """
    config = _scheduled_config()
    client = MockModelClient(responder=_disagree_responder)

    transcript = run_debate(config, {}, _registry(client), sleep=_no_sleep)

    assert isinstance(transcript, Transcript)

    # Round 0: the moderator/leader is the only active node (Req 4.1).
    round0 = [m for m in transcript.messages if m.round_index == 0]
    assert [m.node_id for m in round0] == ["mod"]
    assert round0[0].role == "leader"

    # Round 1: sequential debaters in the declared order d1 -> d2 (Req 4.4).
    round1 = [m for m in transcript.messages if m.round_index == 1]
    assert [m.node_id for m in round1] == ["d1", "d2"]
    assert all(m.role == "debater" for m in round1)
    # Distinct steps => one-at-a-time (sequential): each turn its own step.
    assert len({m.step for m in round1}) == 2

    # Round 2: simultaneous debaters => both share a single step (Req 4.4).
    round2 = [m for m in transcript.messages if m.round_index == 2]
    assert {m.node_id for m in round2} == {"d1", "d2"}
    assert len({m.step for m in round2}) == 1

    # Terminal judges-only stage: the pure judge never speaks in a round
    # (Req 4.5) — it only produces the final judge turn at the agreement step.
    assert all(m.node_id != "j" for m in transcript.messages if m.round_index < 3)
    judge_turns = [m for m in transcript.messages if m.role == "judge"]
    assert [m.node_id for m in judge_turns] == ["j"]


# ---------------------------------------------------------------------------
# 2. Early stop fires when the mock debaters agree (Req 4.6, 5.3)
# ---------------------------------------------------------------------------


def test_consensus_early_stop_fires_when_debaters_agree():
    """A debater consensus at/after ``min_rounds`` stops before the planned horizon.

    With ``stop.min_rounds == 2`` the earliest a stop may fire is after round 1
    (``round_index + 1 == 2``). The debaters agree from the opening arguments
    on, so the ``consensus`` probe resolves confidently after round 1 and the
    orchestrator finalizes without executing the later stages (Req 4.6, 5.3).
    ``transcript.rounds`` records the *executed* count (2), strictly fewer than
    the four scheduled stages.
    """
    config = _scheduled_config(min_rounds=2)
    client = MockModelClient(responder=_agree_responder)

    transcript = run_debate(config, {}, _registry(client), sleep=_no_sleep)

    # Stopped after round 1: fewer executed rounds than the four planned stages.
    assert transcript.rounds == 2
    assert transcript.rounds < len(config.interaction.protocol.schedule)

    # Only the opening (round 0) and the sequential debate (round 1) ran; the
    # simultaneous rebuttal (stage 2) and the judge stage (stage 3) did not.
    assert sorted({m.round_index for m in transcript.messages}) == [0, 1]
    assert all(m.role != "judge" for m in transcript.messages)

    # The debate still produced a confident decision from the agreed answer.
    assert transcript.decision is not None
    assert transcript.decision.undecided is False
    assert transcript.decision.decision == "AGREE"


def test_min_rounds_floor_blocks_an_even_earlier_stop():
    """The ``min_rounds`` floor forbids stopping after round 0 (Req 5.1 context).

    Even though the single opening speaker trivially "agrees" with itself after
    round 0, ``min_rounds == 2`` forbids a stop that early, so round 1 still
    runs. This guards the early stop against collapsing to the opening round.
    """
    config = _scheduled_config(min_rounds=2)
    client = MockModelClient(responder=_agree_responder)

    transcript = run_debate(config, {}, _registry(client), sleep=_no_sleep)

    # Round 1 was reached despite a "consensus-looking" round 0.
    assert 1 in {m.round_index for m in transcript.messages}
    assert transcript.rounds >= 2


# ---------------------------------------------------------------------------
# 3. A skipped failing turn does not abort the run (Req 8.2, 8.3)
# ---------------------------------------------------------------------------


def test_failing_turn_is_isolated_and_the_scheduled_run_continues():
    """One agent failing after retries is recorded and skipped; the run completes.

    ``d2`` fails every attempt during the scheduled rounds; the orchestrator
    records a :class:`TranscriptError` for it and continues the round with the
    remaining agents (Req 8.2). The surviving speakers (``mod`` then ``d1``)
    reach a confident consensus, so the run finalizes normally rather than
    aborting because a turn was skipped (Req 8.3).
    """
    config = _scheduled_config(min_rounds=2)
    client = _SelectiveFailClient(fail_node_id="d2")

    transcript = run_debate(
        config, {}, _registry(client),
        retry_policy=RetryPolicy(max_attempts=1, base_delay_s=0.0),
        sleep=_no_sleep,
    )

    # The failing turn was recorded (identifying the agent) but the run went on.
    assert [e.node_id for e in transcript.errors] == ["d2"]
    assert transcript.errors[0].round_index == 1
    assert "d2" in transcript.errors[0].message

    # ``d2`` never produced a message; the survivors did.
    assert all(m.node_id != "d2" for m in transcript.messages)
    surviving = {m.node_id for m in transcript.messages}
    assert "mod" in surviving and "d1" in surviving

    # The run completed with a decision despite the skipped turn (Req 8.3).
    assert transcript.decision is not None
    assert transcript.decision.decision == "AGREE"
    # Early stop still fired on the surviving debaters' consensus.
    assert transcript.rounds < len(config.interaction.protocol.schedule)


# ---------------------------------------------------------------------------
# 4. The final AgreementResult comes from the judge stage (Req 4.5, 4.6)
# ---------------------------------------------------------------------------


def test_final_decision_is_produced_by_the_terminal_judge_stage():
    """When no consensus is reached, the terminal judge stage decides the debate.

    The debaters disagree across all rounds, so the ``consensus`` stop never
    fires and the full four-stage horizon runs — including the terminal
    judges-only stage (Req 4.5). The collective ``consensus`` step is therefore
    inconclusive and ``hybrid`` escalates to the deciding judge, whose reply
    becomes the final :class:`AgreementResult` (Req 4.6 complement: no early
    stop => planned horizon + judge).
    """
    config = _scheduled_config(min_rounds=2)
    client = MockModelClient(responder=_disagree_responder)

    transcript = run_debate(config, {}, _registry(client), sleep=_no_sleep)

    # No early stop: every planned round executed.
    assert transcript.rounds == len(config.interaction.protocol.schedule)

    # The deciding judge produced exactly one judge turn and the final decision.
    judge_turns = [m for m in transcript.messages if m.role == "judge"]
    assert [m.node_id for m in judge_turns] == ["j"]

    decision = transcript.decision
    assert decision is not None
    assert decision.decision == "JUDGE-DECIDES"
    # The decision came through the hybrid judge fallback, not a debater vote.
    assert decision.authority == "hybrid"
    assert decision.detail is not None
    assert "judge" in decision.detail.lower()
