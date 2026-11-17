"""Unit tests for the flexible-round-orchestration schema additions.

These cover the additive ``Protocol.schedule`` (``list[RoundSpec] | None``) and
``Protocol.stop`` (``StopCondition | None``) fields introduced by this feature:

* defaults (both ``None``), round-trip of an artifact omitting both fields, and
  that ``SCHEMA_VERSION`` is unchanged (Req 1.1, 1.2, 1.3, 2.4);
* field-level ``Literal`` / ``ge`` rejection of invalid ``mechanism`` /
  ``ordering`` / ``mode`` / ``min_rounds`` before the model is constructed, and
  that ``coordinator`` is not an accepted ``RoundSpec.ordering`` value
  (Req 1.9, 1.10, 7.7);
* the cross-field ``MADConfig`` validators: unknown refs, non-subset ``order``,
  empty ``schedule``, and out-of-range ``min_rounds`` for both the schedule and
  uniform modes (Req 7.1, 7.2, 7.3, 7.5, 7.6);
* ``validation_error_to_fields`` preserving the field path and reason for a
  schedule / stop failure (Req 8.4).

They depend only on pydantic + the ``mad`` package, matching
``test_config_schema.py``.
"""

import pytest
from pydantic import ValidationError

from mad.taxonomy.schema import (
    SCHEMA_VERSION,
    MADConfig,
    RoundSpec,
    StopCondition,
    validation_error_to_fields,
)


# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------


def _minimal_config(**overrides) -> MADConfig:
    """A minimal valid config: one debater node + minimal input_spec.

    Mirrors the builder in ``test_config_schema.py`` so these schedule/stop
    tests share the same baseline fixture.
    """
    data = {
        "name": "Minimal",
        "participants": {
            "nodes": [{"id": "alice", "label": "Alice", "roles": ["debater"]}]
        },
        "input_spec": {"template": "Classify {{x}}", "placeholders": ["x"]},
    }
    data.update(overrides)
    return MADConfig.model_validate(data)


# Two-debater participants used by most schedule tests (so ``order`` /
# ``participants`` subsets have something to reference).
_TWO_NODES = {
    "nodes": [
        {"id": "alice", "label": "Alice", "roles": ["debater"]},
        {"id": "bob", "label": "Bob", "roles": ["debater"]},
    ]
}


# ---------------------------------------------------------------------------
# Defaults, omission round-trip, and schema version (Req 1.1, 1.2, 1.3, 2.4)
# ---------------------------------------------------------------------------


def test_schedule_and_stop_default_to_none():
    cfg = _minimal_config()
    assert cfg.interaction.protocol.schedule is None
    assert cfg.interaction.protocol.stop is None


def test_artifact_omitting_schedule_and_stop_round_trips_as_none():
    # An artifact whose protocol omits both fields deserializes without error
    # and survives a model_dump -> model_validate round trip with both None.
    cfg = _minimal_config(interaction={"protocol": {"mechanism": "sequential"}})
    assert cfg.interaction.protocol.schedule is None
    assert cfg.interaction.protocol.stop is None

    dumped = cfg.model_dump()
    assert dumped["interaction"]["protocol"]["schedule"] is None
    assert dumped["interaction"]["protocol"]["stop"] is None

    reloaded = MADConfig.model_validate(dumped)
    assert reloaded.interaction.protocol.schedule is None
    assert reloaded.interaction.protocol.stop is None
    assert reloaded == cfg


def test_schema_version_unchanged_by_new_fields():
    # The additive fields must not bump the artifact schema version.
    assert SCHEMA_VERSION == "1.0"
    assert _minimal_config().schema_version == SCHEMA_VERSION == "1.0"


def test_roundspec_and_stopcondition_defaults():
    # Defaults of the nested models themselves (Req 1.5-1.8).
    spec = RoundSpec()
    assert spec.mechanism == "sequential"
    assert spec.ordering == "fixed"
    assert spec.participants == []
    assert spec.order == []
    assert spec.stop_hint is False
    assert spec.label is None

    stop = StopCondition()
    assert stop.mode == "consensus"
    assert stop.min_rounds == 1


# ---------------------------------------------------------------------------
# Enum / constraint rejection before construction (Req 1.9, 1.10, 7.7)
# ---------------------------------------------------------------------------


def test_invalid_roundspec_mechanism_rejected():
    with pytest.raises(ValidationError) as exc:
        _minimal_config(
            interaction={"protocol": {"schedule": [{"mechanism": "hybrid"}]}}
        )
    msg = str(exc.value)
    assert "mechanism" in msg


def test_invalid_roundspec_ordering_rejected():
    with pytest.raises(ValidationError) as exc:
        _minimal_config(
            interaction={"protocol": {"schedule": [{"ordering": "bogus"}]}}
        )
    assert "ordering" in str(exc.value)


def test_roundspec_ordering_does_not_accept_coordinator():
    # ``coordinator`` is a valid Protocol.ordering value but must NOT be an
    # accepted RoundSpec.ordering value (Req 1.6, 7.7). It is rejected at field
    # parse time by the Literal, before any model is constructed.
    with pytest.raises(ValidationError) as exc:
        _minimal_config(
            interaction={"protocol": {"schedule": [{"ordering": "coordinator"}]}}
        )
    errors = exc.value.errors()
    ordering_errors = [
        e for e in errors if e.get("loc", ())[-1:] == ("ordering",)
    ]
    assert ordering_errors, f"expected an ordering field error, got {errors}"
    # Directly constructing the nested model rejects it too.
    with pytest.raises(ValidationError):
        RoundSpec(ordering="coordinator")


def test_invalid_stop_mode_rejected():
    with pytest.raises(ValidationError) as exc:
        _minimal_config(
            interaction={"protocol": {"stop": {"mode": "whenever"}}}
        )
    assert "mode" in str(exc.value)


@pytest.mark.parametrize("bad_min_rounds", [0, -1])
def test_stop_min_rounds_below_one_rejected(bad_min_rounds):
    with pytest.raises(ValidationError) as exc:
        _minimal_config(
            interaction={"protocol": {"stop": {"min_rounds": bad_min_rounds}}}
        )
    assert "min_rounds" in str(exc.value)


def test_valid_schedule_and_stop_accepted():
    cfg = _minimal_config(
        participants=_TWO_NODES,
        interaction={
            "protocol": {
                "max_rounds": 3,
                "schedule": [
                    {"mechanism": "sequential", "participants": ["alice"]},
                    {
                        "mechanism": "simultaneous",
                        "participants": ["alice", "bob"],
                        "order": ["bob", "alice"],
                    },
                ],
                "stop": {"mode": "consensus", "min_rounds": 2},
            }
        },
    )
    assert cfg.interaction.protocol.schedule is not None
    assert len(cfg.interaction.protocol.schedule) == 2
    assert cfg.interaction.protocol.schedule[1].order == ["bob", "alice"]
    assert cfg.interaction.protocol.stop.min_rounds == 2


# ---------------------------------------------------------------------------
# Cross-field validator: schedule refs + subset order + empty schedule
# (Req 7.1, 7.2, 7.3)
# ---------------------------------------------------------------------------


def test_schedule_participant_ref_must_exist():
    with pytest.raises(ValidationError) as exc:
        _minimal_config(
            participants=_TWO_NODES,
            interaction={
                "protocol": {
                    "schedule": [
                        {"participants": ["alice"]},
                        {"participants": ["ghost"]},
                    ]
                }
            },
        )
    msg = str(exc.value)
    # Message identifies the 0-based stage index and the offending id.
    assert "schedule stage 1" in msg
    assert "ghost" in msg


def test_schedule_order_ref_must_exist():
    with pytest.raises(ValidationError) as exc:
        _minimal_config(
            participants=_TWO_NODES,
            interaction={
                "protocol": {
                    "schedule": [
                        {"participants": ["alice", "bob"], "order": ["ghost"]}
                    ]
                }
            },
        )
    msg = str(exc.value)
    assert "schedule stage 0" in msg
    assert "ghost" in msg


def test_schedule_order_must_be_subset_of_effective_participants():
    # ``bob`` exists but is not in this round's effective participant set
    # (participants restricted to ``alice``), so a non-subset order is rejected.
    with pytest.raises(ValidationError) as exc:
        _minimal_config(
            participants=_TWO_NODES,
            interaction={
                "protocol": {
                    "schedule": [
                        {"participants": ["alice"], "order": ["alice", "bob"]}
                    ]
                }
            },
        )
    msg = str(exc.value)
    assert "schedule stage 0" in msg
    assert "subset/permutation" in msg
    assert "bob" in msg


def test_schedule_order_permutation_of_all_nodes_accepted():
    # Empty participants == all nodes; a permutation of all nodes is valid.
    cfg = _minimal_config(
        participants=_TWO_NODES,
        interaction={
            "protocol": {"schedule": [{"order": ["bob", "alice"]}]}
        },
    )
    assert cfg.interaction.protocol.schedule[0].order == ["bob", "alice"]


def test_empty_schedule_list_rejected():
    with pytest.raises(ValidationError) as exc:
        _minimal_config(interaction={"protocol": {"schedule": []}})
    msg = str(exc.value)
    assert "schedule must be non-empty" in msg
    # The message steers the author to use null for uniform rounds.
    assert "null" in msg


# ---------------------------------------------------------------------------
# Cross-field validator: stop.min_rounds range (Req 7.4, 7.5, 7.6)
# ---------------------------------------------------------------------------


def test_min_rounds_may_not_exceed_schedule_length():
    with pytest.raises(ValidationError) as exc:
        _minimal_config(
            participants=_TWO_NODES,
            interaction={
                "protocol": {
                    "schedule": [
                        {"participants": ["alice"]},
                        {"participants": ["bob"]},
                    ],
                    "stop": {"min_rounds": 3},
                }
            },
        )
    msg = str(exc.value)
    # Reports both stop.min_rounds and the schedule stage count.
    assert "min_rounds" in msg
    assert "3" in msg
    assert "2" in msg


def test_min_rounds_equal_to_schedule_length_accepted():
    cfg = _minimal_config(
        participants=_TWO_NODES,
        interaction={
            "protocol": {
                "schedule": [
                    {"participants": ["alice"]},
                    {"participants": ["bob"]},
                ],
                "stop": {"min_rounds": 2},
            }
        },
    )
    assert cfg.interaction.protocol.stop.min_rounds == 2


def test_min_rounds_may_not_exceed_max_rounds_when_uniform():
    with pytest.raises(ValidationError) as exc:
        _minimal_config(
            interaction={
                "protocol": {"max_rounds": 2, "stop": {"min_rounds": 5}}
            }
        )
    msg = str(exc.value)
    # Reports both stop.min_rounds and max_rounds.
    assert "min_rounds" in msg
    assert "5" in msg
    assert "2" in msg


def test_min_rounds_within_max_rounds_when_uniform_accepted():
    cfg = _minimal_config(
        interaction={
            "protocol": {"max_rounds": 3, "stop": {"min_rounds": 3}}
        }
    )
    assert cfg.interaction.protocol.stop.min_rounds == 3
    assert cfg.interaction.protocol.schedule is None


# ---------------------------------------------------------------------------
# validation_error_to_fields preserves path + reason (Req 8.4)
# ---------------------------------------------------------------------------


def test_schedule_failure_surfaces_as_field_error():
    with pytest.raises(ValidationError) as exc:
        _minimal_config(interaction={"protocol": {"schedule": []}})
    fields = validation_error_to_fields(exc.value)
    assert all(set(f.keys()) == {"field", "message"} for f in fields)
    # The originating rejection reason is preserved in a field entry.
    assert any("schedule must be non-empty" in f["message"] for f in fields)


def test_stop_min_rounds_failure_surfaces_as_field_error_with_path():
    with pytest.raises(ValidationError) as exc:
        _minimal_config(
            participants=_TWO_NODES,
            interaction={
                "protocol": {
                    "schedule": [{"participants": ["alice"]}],
                    "stop": {"min_rounds": 2},
                }
            },
        )
    fields = validation_error_to_fields(exc.value)
    assert any("min_rounds" in f["message"] for f in fields)


def test_invalid_stop_mode_field_error_preserves_path():
    # A field-level (Literal) failure keeps the dotted path to stop.mode.
    with pytest.raises(ValidationError) as exc:
        _minimal_config(
            interaction={"protocol": {"stop": {"mode": "whenever"}}}
        )
    fields = validation_error_to_fields(exc.value)
    assert any(
        f["field"].endswith("stop.mode") or f["field"].endswith("mode")
        for f in fields
    ), f"expected a stop.mode field path, got {[f['field'] for f in fields]}"
