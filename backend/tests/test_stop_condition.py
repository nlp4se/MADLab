"""Unit tests for the orchestrator's stop-condition evaluator.

These exercise :func:`mad.engine.orchestrator._should_stop_after_round`
directly (no model calls, no ``run_debate``): a :class:`Transcript` is built by
hand, :class:`AgentMessage` turns are appended for a round, and the evaluator is
called with the config whose ``interaction.protocol.stop`` selects the mode
under test. This keeps the focus on the pure decision logic the orchestrator
delegates to the evaluator.

Covered behaviours (design "StopCondition evaluator"):

* ``never`` never stops early -> the full planned horizon runs.
* ``consensus`` stops exactly where the legacy consensus probe did (confident
  unanimous outputs stop; a split does not).
* ``authority_finalize`` stops on a confident judge/moderator decision and on an
  explicit structured ``finalize`` signal.
* the ``min_rounds`` floor is respected (no early stop below it, regardless of
  mode).
* a probe exception is swallowed -> no stop.
* ``transcript.rounds`` records the executed-round count on an early stop (an
  integration-flavoured check through ``run_debate`` with a mock client).

Validates: Requirements 4.6, 5.1, 5.2, 5.3, 5.4, 5.5, 5.7, 5.8, 8.1
"""

from __future__ import annotations

import pytest

from mad.engine.orchestrator import _should_stop_after_round, run_debate
from mad.engine.transcript import AgentMessage, Transcript
from mad.providers.base import MockModelClient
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
    StopCondition,
)
from mad.taxonomy.templates import fully_connected_topology


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _no_sleep(_seconds: float) -> None:
    """A no-op sleep so backoff never actually waits during tests."""


def _registry(client) -> ProviderRegistry:
    """Registry whose single provider always resolves to ``client``."""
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


def _config(
    *,
    roles: dict[str, list[str]],
    stop: StopCondition | None,
    authority: str = "collective",
    resolution: str = "consensus",
    max_rounds: int = 5,
    exit_nodes=None,
) -> MADConfig:
    """Build a config over ``roles`` (id -> roles) with a given StopCondition.

    ``max_rounds`` stays comfortably above ``stop.min_rounds`` so the uniform
    cross-field validator (``min_rounds in 1..max_rounds``) always passes.
    """
    nodes = [
        ParticipantNode(id=i, label=i.upper(), roles=r, system_prompt=f"You are {i}.")
        for i, r in roles.items()
    ]
    ids = [n.id for n in nodes]
    topology = fully_connected_topology(ids)
    if exit_nodes is not None:
        topology = topology.model_copy(update={"exit_nodes": exit_nodes})
    return MADConfig(
        name="stop-eval",
        participants=Participants(nodes=nodes),
        interaction=Interaction(
            topology=topology,
            protocol=Protocol(
                mechanism="sequential",
                max_rounds=max_rounds,
                ordering="fixed",
                order=ids,
                stop=stop,
            ),
            format=Format(content=ContentSpec(strategy="verbatim")),
        ),
        agreement=Agreement(authority=authority, resolution=resolution),
    )


def _transcript() -> Transcript:
    """A bare transcript the tests populate round by round."""
    return Transcript(config_id="c", config_name="c", instance={}, resolved_input="task")


def _add_round(
    transcript: Transcript,
    round_index: int,
    turns: list[tuple[str, str]],
    *,
    role: str = "debater",
    structured: dict | None = None,
) -> None:
    """Append ``turns`` (``(node_id, content)``) for ``round_index``."""
    for node_id, content in turns:
        transcript.messages.append(
            AgentMessage(
                node_id=node_id,
                round_index=round_index,
                content=content,
                role=role,
                structured=structured,
            )
        )


# ---------------------------------------------------------------------------
# mode == "never": the full horizon runs
# ---------------------------------------------------------------------------


def test_never_does_not_stop_even_on_unanimous_outputs():
    """``never`` keeps running regardless of what the round produced (Req 5.2)."""
    config = _config(
        roles={"a": ["debater"], "b": ["debater"]},
        stop=StopCondition(mode="never", min_rounds=1),
    )
    transcript = _transcript()
    # A perfectly unanimous round would stop a consensus debate; never ignores it.
    _add_round(transcript, 0, [("a", "yes"), ("b", "yes")])

    assert _should_stop_after_round(config, 0, transcript) is False


# ---------------------------------------------------------------------------
# mode == "consensus": stops exactly where the legacy probe did
# ---------------------------------------------------------------------------


def test_consensus_stops_on_unanimous_round():
    """A confident unanimous consensus round stops early (Req 5.3)."""
    config = _config(
        roles={"a": ["debater"], "b": ["debater"]},
        stop=StopCondition(mode="consensus", min_rounds=1),
    )
    transcript = _transcript()
    _add_round(transcript, 0, [("a", "yes"), ("b", "yes")])

    assert _should_stop_after_round(config, 0, transcript) is True


def test_consensus_does_not_stop_on_a_split_round():
    """A split consensus round stays undecided -> no early stop (Req 5.3)."""
    config = _config(
        roles={"a": ["debater"], "b": ["debater"]},
        stop=StopCondition(mode="consensus", min_rounds=1),
    )
    transcript = _transcript()
    _add_round(transcript, 0, [("a", "yes"), ("b", "no")])

    assert _should_stop_after_round(config, 0, transcript) is False


def test_consensus_honors_exit_nodes_like_the_legacy_probe():
    """With ``exit_nodes`` the probe aggregates only the listed node (Req 5.7)."""
    # 'a' and 'b' disagree, but only 'a' feeds End -> 'a' alone is unanimous.
    config = _config(
        roles={"a": ["debater"], "b": ["debater"]},
        stop=StopCondition(mode="consensus", min_rounds=1),
        exit_nodes=["a"],
    )
    transcript = _transcript()
    _add_round(transcript, 0, [("a", "yes"), ("b", "no")])

    assert _should_stop_after_round(config, 0, transcript) is True


def test_consensus_no_outputs_does_not_stop():
    """An empty latest round cannot resolve -> do not stop (Req 5.3)."""
    config = _config(
        roles={"a": ["debater"], "b": ["debater"]},
        stop=StopCondition(mode="consensus", min_rounds=1),
    )
    assert _should_stop_after_round(config, 0, _transcript()) is False


# ---------------------------------------------------------------------------
# mode == "authority_finalize": confident judge decision or explicit signal
# ---------------------------------------------------------------------------


def test_authority_finalize_stops_on_confident_judge_decision():
    """A confident deciding-judge output finalizes the debate (Req 5.4).

    The deciding authority is the first ``judge``-role node
    (:func:`_deciding_judge`). The probe resolves that authority's own output
    with the configured agreement; a ``collective`` consensus over the single
    judge output is unanimous (confident), so the debate finalizes. A
    ``judge_based`` authority is intentionally *not* used here: the probe runs
    ``resolve_agreement`` without a ``judge_fn``, which only the collective path
    can resolve offline.
    """
    config = _config(
        roles={"a": ["debater"], "j": ["judge"]},
        stop=StopCondition(mode="authority_finalize", min_rounds=1),
        authority="collective",
        resolution="consensus",
    )
    transcript = _transcript()
    _add_round(transcript, 0, [("a", "argue")])
    # The judge's own latest-round output resolves confidently (unanimous of one).
    _add_round(transcript, 0, [("j", "DECIDED")], role="judge")

    assert _should_stop_after_round(config, 0, transcript) is True


def test_authority_finalize_stops_on_explicit_finalize_signal():
    """A structured ``finalize: true`` from the authority stops early (Req 5.5).

    The explicit signal is checked before any ``resolve_agreement`` call, so it
    fires even when the authority's text alone would not resolve confidently.
    """
    config = _config(
        roles={"a": ["debater"], "j": ["judge"]},
        stop=StopCondition(mode="authority_finalize", min_rounds=1),
        authority="collective",
        resolution="consensus",
    )
    transcript = _transcript()
    _add_round(transcript, 0, [("a", "argue")])
    _add_round(
        transcript,
        0,
        [("j", "still thinking")],
        role="judge",
        structured={"finalize": True},
    )

    assert _should_stop_after_round(config, 0, transcript) is True


def test_authority_finalize_does_not_stop_without_authority_output():
    """No deciding authority output in the latest round -> do not stop (Req 5.4)."""
    config = _config(
        roles={"a": ["debater"], "j": ["judge"]},
        stop=StopCondition(mode="authority_finalize", min_rounds=1),
        authority="collective",
        resolution="consensus",
    )
    transcript = _transcript()
    _add_round(transcript, 0, [("a", "argue")])  # judge never spoke this round

    assert _should_stop_after_round(config, 0, transcript) is False


def test_authority_finalize_does_not_stop_when_authority_is_undecided():
    """A non-finalizing, inconclusive authority output keeps the debate going."""
    config = _config(
        roles={"a": ["debater"], "j1": ["judge"]},
        stop=StopCondition(mode="authority_finalize", min_rounds=1),
        authority="collective",
        resolution="consensus",
    )
    transcript = _transcript()
    _add_round(transcript, 0, [("a", "argue")])
    # The authority (first judge 'j1') emits two conflicting turns this round:
    # consensus over them is split -> undecided, and no finalize signal.
    _add_round(
        transcript,
        0,
        [("j1", "lean yes"), ("j1", "lean no")],
        role="judge",
    )

    assert _should_stop_after_round(config, 0, transcript) is False


# ---------------------------------------------------------------------------
# min_rounds floor: no early stop below the floor, any mode (Req 5.1, 5.8)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["consensus", "authority_finalize"])
def test_min_rounds_floor_blocks_stop_before_the_floor(mode):
    """Below ``min_rounds`` the evaluator never stops, even when it otherwise would."""
    roles = {"a": ["debater"], "j": ["judge"]}
    config = _config(
        roles=roles,
        stop=StopCondition(mode=mode, min_rounds=3),
        authority="collective",
        resolution="consensus",
    )
    transcript = _transcript()
    # A round that would otherwise stop (unanimous / confident judge)...
    _add_round(transcript, 0, [("a", "yes")])
    _add_round(transcript, 0, [("j", "DECIDED")], role="judge")

    # round_index 0 -> executed 1 < min_rounds 3 -> no stop.
    assert _should_stop_after_round(config, 0, transcript) is False
    # round_index 1 -> executed 2 < 3 -> still no stop.
    assert _should_stop_after_round(config, 1, transcript) is False


def test_min_rounds_floor_allows_stop_at_the_floor():
    """At ``round_index + 1 == min_rounds`` a confident round may stop (Req 5.1)."""
    config = _config(
        roles={"a": ["debater"], "b": ["debater"]},
        stop=StopCondition(mode="consensus", min_rounds=2),
    )
    transcript = _transcript()
    _add_round(transcript, 1, [("a", "yes"), ("b", "yes")])

    # round_index 1 -> executed 2 == min_rounds 2 -> floor satisfied, stop.
    assert _should_stop_after_round(config, 1, transcript) is True


# ---------------------------------------------------------------------------
# Legacy compatibility: stop is None (Req 5.8)
# ---------------------------------------------------------------------------


def test_stop_none_consensus_resolution_uses_legacy_probe():
    """``stop=None`` + consensus resolution behaves like the legacy probe."""
    config = _config(
        roles={"a": ["debater"], "b": ["debater"]},
        stop=None,
        resolution="consensus",
    )
    unanimous = _transcript()
    _add_round(unanimous, 0, [("a", "yes"), ("b", "yes")])
    assert _should_stop_after_round(config, 0, unanimous) is True

    split = _transcript()
    _add_round(split, 0, [("a", "yes"), ("b", "no")])
    assert _should_stop_after_round(config, 0, split) is False


def test_stop_none_non_consensus_resolution_never_stops():
    """``stop=None`` + a non-consensus resolution never stops early (Req 5.8)."""
    config = _config(
        roles={"a": ["debater"], "b": ["debater"]},
        stop=None,
        resolution="majority_vote",
    )
    transcript = _transcript()
    # Even a unanimous majority_vote round does not trigger a legacy early stop.
    _add_round(transcript, 0, [("a", "yes"), ("b", "yes")])

    assert _should_stop_after_round(config, 0, transcript) is False


# ---------------------------------------------------------------------------
# Probe exception is swallowed -> no stop (Req 8.1)
# ---------------------------------------------------------------------------


def test_probe_exception_is_swallowed_and_does_not_stop(monkeypatch):
    """Any exception raised inside the probe is treated as "do not stop" (Req 8.1)."""
    import mad.engine.orchestrator as orch

    def boom(*_args, **_kwargs):
        raise RuntimeError("probe blew up")

    # resolve_agreement is the probe's single decision call; make it explode.
    monkeypatch.setattr(orch, "resolve_agreement", boom)

    config = _config(
        roles={"a": ["debater"], "b": ["debater"]},
        stop=StopCondition(mode="consensus", min_rounds=1),
    )
    transcript = _transcript()
    _add_round(transcript, 0, [("a", "yes"), ("b", "yes")])

    assert _should_stop_after_round(config, 0, transcript) is False


# ---------------------------------------------------------------------------
# Executed-round count recorded on early stop (Req 4.6) — through run_debate
# ---------------------------------------------------------------------------


def test_executed_round_count_recorded_on_early_stop():
    """``transcript.rounds`` equals the executed count when a stop fires early."""
    config = _bind(
        _config(
            roles={"a": ["debater"], "b": ["debater"]},
            stop=StopCondition(mode="consensus", min_rounds=1),
            max_rounds=5,
        )
    )
    # Always unanimous -> the consensus probe stops after the first round.
    client = MockModelClient(responder=lambda *a: "agree")

    transcript = run_debate(config, {}, _registry(client), sleep=_no_sleep)

    assert transcript.rounds == 1  # stopped after round 0, not max_rounds (5)
    assert len(transcript.messages) == 2  # one turn per debater, single round


def test_never_mode_runs_the_full_horizon_through_run_debate():
    """``mode='never'`` runs every planned round even on unanimous outputs (Req 5.2)."""
    config = _bind(
        _config(
            roles={"a": ["debater"], "b": ["debater"]},
            stop=StopCondition(mode="never", min_rounds=1),
            max_rounds=3,
        )
    )
    client = MockModelClient(responder=lambda *a: "agree")  # unanimous every round

    transcript = run_debate(config, {}, _registry(client), sleep=_no_sleep)

    assert transcript.rounds == 3  # no early stop despite unanimous agreement
