"""Persistence round-trip test for the flexible-round-orchestration feature.

Task 5.2 — prove that a scheduled ``MADConfig`` survives the exact
``config_snapshot`` serialization used by the persistence / job layers with no
migration step, so ``backend/app/db/models.py`` and
``backend/app/jobs/runner.py`` stay unchanged.

How the snapshot flows through the codebase (verified by reading the sources):

* ``app/services/executions.py::create_execution`` captures the snapshot via
  ``config.model_dump(mode="json")`` and stores it verbatim on the
  ``Execution.config_snapshot`` JSON column (``app/db/models.py``).
* ``app/jobs/runner.py::_prepare`` reloads it with
  ``MADConfig.model_validate(row.config_snapshot)`` — a plain Pydantic validate
  with no migration hook anywhere in between.

These tests reproduce that round trip in-process (no DB needed: the column is a
verbatim JSON dict) and assert the scheduled ``Protocol`` comes back equal, the
``schema_version`` is unchanged ("1.0"), and that the raw validate suffices —
there is no migration function to invoke.

Covers Requirements 2.5 (load without a migration step; absent schedule/stop ->
None) and 2.6 (round-tripped scheduled Protocol fields are equal).
"""

from __future__ import annotations

import inspect

from mad.taxonomy.schema import SCHEMA_VERSION, MADConfig, Protocol

import app.jobs.runner as runner_module
import app.db.models as models_module


# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------


def _scheduled_config() -> MADConfig:
    """A valid config carrying a non-trivial schedule + stop condition.

    Three participants so a schedule can express a leader-solo opening round,
    a reordered sequential debate round, and a terminal judges-only round — the
    full set of ``RoundSpec`` fields plus a ``StopCondition`` are exercised.
    """
    return MADConfig.model_validate(
        {
            "name": "Scheduled Debate",
            "participants": {
                "nodes": [
                    {"id": "mod", "label": "Moderator", "roles": ["leader"]},
                    {"id": "alice", "label": "Alice", "roles": ["debater"]},
                    {"id": "judge", "label": "Judge", "roles": ["judge"]},
                ]
            },
            "interaction": {
                "protocol": {
                    "mechanism": "sequential",
                    "max_rounds": 3,
                    "ordering": "fixed",
                    "order": ["mod", "alice", "judge"],
                    "phases": [
                        {"mechanism": "sequential", "participants": ["mod", "alice"]},
                        {"mechanism": "simultaneous", "participants": ["alice"]},
                    ],
                    "schedule": [
                        {
                            "mechanism": "sequential",
                            "ordering": "fixed",
                            "participants": ["mod"],
                            "stop_hint": False,
                            "label": "Opening",
                        },
                        {
                            "mechanism": "simultaneous",
                            "ordering": "fixed",
                            "participants": ["mod", "alice"],
                            "order": ["alice", "mod"],
                            "stop_hint": True,
                            "label": "Debate",
                        },
                        {
                            "mechanism": "sequential",
                            "ordering": "randomized",
                            "participants": ["judge"],
                            "label": "Verdict",
                        },
                    ],
                    "stop": {"mode": "consensus", "min_rounds": 2},
                }
            },
            "agreement": {"authority": "judge_based", "resolution": "argument_evaluation"},
            "input_spec": {"template": "Classify {{x}}", "placeholders": ["x"]},
        }
    )


def _snapshot(config: MADConfig) -> dict:
    """Serialize exactly as ``create_execution`` does for ``config_snapshot``."""
    return config.model_dump(mode="json")


def _reload(snapshot: dict) -> MADConfig:
    """Deserialize exactly as the job runner's ``_prepare`` does."""
    return MADConfig.model_validate(snapshot)


# ---------------------------------------------------------------------------
# Req 2.6 — round-tripped scheduled Protocol fields are equal
# ---------------------------------------------------------------------------


def test_scheduled_protocol_round_trips_field_for_field():
    original = _scheduled_config()
    reloaded = _reload(_snapshot(original))

    orig_proto = original.interaction.protocol
    new_proto = reloaded.interaction.protocol

    # Every field named by Requirement 2.6 compares equal across the round trip.
    assert new_proto.schedule == orig_proto.schedule
    assert new_proto.stop == orig_proto.stop
    assert new_proto.mechanism == orig_proto.mechanism
    assert new_proto.max_rounds == orig_proto.max_rounds
    assert new_proto.ordering == orig_proto.ordering
    assert new_proto.order == orig_proto.order
    assert new_proto.phases == orig_proto.phases

    # And the Protocol as a whole is equal (catches any field drift).
    assert new_proto == orig_proto


def test_scheduled_protocol_round_trip_preserves_roundspec_detail():
    original = _scheduled_config()
    reloaded = _reload(_snapshot(original))

    schedule = reloaded.interaction.protocol.schedule
    assert schedule is not None
    assert len(schedule) == 3

    opening, debate, verdict = schedule
    assert (opening.mechanism, opening.participants, opening.label) == (
        "sequential",
        ["mod"],
        "Opening",
    )
    assert debate.mechanism == "simultaneous"
    assert debate.participants == ["mod", "alice"]
    assert debate.order == ["alice", "mod"]
    assert debate.stop_hint is True
    assert verdict.ordering == "randomized"
    assert verdict.participants == ["judge"]

    stop = reloaded.interaction.protocol.stop
    assert stop is not None
    assert (stop.mode, stop.min_rounds) == ("consensus", 2)


def test_whole_config_round_trips_equal():
    # The verbatim snapshot plus a plain validate reproduces the entire config,
    # not just the Protocol — the snapshot is a lossless copy.
    original = _scheduled_config()
    assert _reload(_snapshot(original)) == original


# ---------------------------------------------------------------------------
# Req 2.5 — load without a migration step; absent schedule/stop -> None
# ---------------------------------------------------------------------------


def test_schema_version_unchanged_by_scheduled_snapshot():
    original = _scheduled_config()
    snapshot = _snapshot(original)

    # The additive fields do not bump the artifact schema version.
    assert snapshot["schema_version"] == "1.0"
    assert _reload(snapshot).schema_version == SCHEMA_VERSION == "1.0"


def test_pre_feature_snapshot_loads_without_migration_as_none():
    # A snapshot written before schedule/stop existed simply omits both keys.
    # Deserializing it is a plain validate (what the runner does) and yields
    # None for both fields — no migration, no error.
    original = _scheduled_config()
    legacy_snapshot = _snapshot(original)
    legacy_snapshot["interaction"]["protocol"].pop("schedule", None)
    legacy_snapshot["interaction"]["protocol"].pop("stop", None)

    reloaded = _reload(legacy_snapshot)
    assert reloaded.interaction.protocol.schedule is None
    assert reloaded.interaction.protocol.stop is None
    # The surrounding (classic) protocol fields are untouched.
    assert reloaded.interaction.protocol.mechanism == "sequential"
    assert reloaded.interaction.protocol.max_rounds == 3


def test_raw_round_trip_needs_no_migration_hook():
    # Demonstrate there is no migration step to run: the persistence model and
    # the job runner expose no migration function, and the runner reloads the
    # snapshot with a bare MADConfig.model_validate.
    assert not any(
        "migrat" in name.lower()
        for name, _ in inspect.getmembers(runner_module)
    )
    assert not any(
        "migrat" in name.lower()
        for name, _ in inspect.getmembers(models_module)
    )

    # The reload path is a plain validate (same call the runner's _prepare uses);
    # feeding the snapshot straight back in with no transformation round-trips.
    original = _scheduled_config()
    snapshot = _snapshot(original)
    assert MADConfig.model_validate(snapshot).interaction.protocol == (
        original.interaction.protocol
    )


def test_protocol_level_round_trip_is_independent_of_container():
    # The Protocol serializes and validates on its own too, confirming the
    # round trip is a property of the schema, not of any migration shim in the
    # persistence/runner layers.
    original = _scheduled_config().interaction.protocol
    reloaded = Protocol.model_validate(original.model_dump(mode="json"))
    assert reloaded == original
