# Implementation Plan: Flexible Round Orchestration

## Overview

This plan adds an optional, additive per-round schedule (`Protocol.schedule: list[RoundSpec] | None`) and a generalized early-termination condition (`Protocol.stop: StopCondition | None`) to the MAD engine, then surfaces them in the Visual Designer via a new Stages timeline panel.

The work lands strictly bottom-up so each step is independently verifiable: schema models and validators first, then the pure scheduler, then the orchestrator stop hook, then tests (unit + property-based + integration), then a persistence round-trip check, and finally the front-end panel. Both new fields default to `None`, so the uniform path stays byte-for-byte unchanged (no `schema_version` bump, no migration).

Implementation language: Python (backend engine) and TypeScript/React (front-end), matching the existing mature codebase. Backend tests use `pytest` + `hypothesis`.

## Tasks

- [x] 1. Add `RoundSpec` and `StopCondition` schema models with optional `Protocol` fields
  - [x] 1.1 Define `RoundSpec` and `StopCondition` models and extend `Protocol`
    - In `backend/mad/taxonomy/schema.py`, add `RoundSpec(_Base)` with `mechanism: Literal["sequential", "simultaneous"] = "sequential"`, `ordering: Literal["fixed", "randomized"] = "fixed"`, `participants: list[str] = Field(default_factory=list)`, `order: list[str] = Field(default_factory=list)`, `stop_hint: bool = False`, `label: Optional[str] = None`
    - Add `StopCondition(_Base)` with `mode: Literal["never", "consensus", "authority_finalize"] = "consensus"` and `min_rounds: int = Field(default=1, ge=1)`
    - Add to `Protocol`: `schedule: Optional[list[RoundSpec]] = None` and `stop: Optional[StopCondition] = None`, both defaulting to `None`
    - Keep `SCHEMA_VERSION` unchanged (no bump); do NOT add `coordinator` to `RoundSpec.ordering`
    - Add `RoundSpec` and `StopCondition` to `__all__`
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 1.9, 1.10, 2.4, 2.5_

  - [x] 1.2 Add MADConfig cross-field validators for schedule and stop
    - In `backend/mad/taxonomy/schema.py`, add `model_validator(mode="after")` methods mirroring `_check_order_and_phase_refs` / `_check_io_nodes`:
      - Reject every `RoundSpec.participants` / `RoundSpec.order` entry that is not an existing participant node id; message identifies the 0-based stage index and offending id
      - Reject a non-empty `RoundSpec.order` that is not a subset/permutation of that round's effective participant set (empty `participants` = all nodes); message identifies the stage index and the offending ids
      - Reject `schedule == []` with a message that `schedule` must be non-empty when set and `null` denotes uniform rounds
      - When `schedule` is present: reject `stop.min_rounds > len(schedule)`, reporting both values
      - When `schedule` is `None`: require `stop.min_rounds` in `1..max_rounds` inclusive; reject `stop.min_rounds > max_rounds`, reporting both values
    - _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 8.4_

  - [x] 1.3 Write unit tests for the schema models and validators
    - Assert defaults (`schedule=None`, `stop=None`), round-trip deserialize of an artifact omitting both fields, and `SCHEMA_VERSION` unchanged
    - Assert invalid `mechanism`/`ordering`/`mode`/`min_rounds` raise `ValidationError` without constructing the model
    - Assert each validator rejects: unknown refs, non-subset `order`, empty `schedule`, out-of-range `min_rounds` (both schedule and uniform modes); and that `coordinator` is not an accepted `RoundSpec.ordering` value
    - Assert `validation_error_to_fields` preserves the field path and reason for a schedule/stop failure
    - _Requirements: 1.3, 1.9, 1.10, 7.1, 7.2, 7.3, 7.5, 7.6, 7.7, 8.4_

- [x] 2. Extend the pure scheduler to honor `protocol.schedule`
  - [x] 2.1 Add `_expand_round_spec` and branch `schedule` on `protocol.schedule`
    - In `backend/mad/engine/protocol.py`, add a private `_expand_round_spec(spec, graph, round_index, default_ids, rng)` that resolves the round's participant universe (`spec.participants` if non-empty else `default_ids`), resolves order (`randomized` -> seeded shuffle of a copy; `fixed` -> `spec.order` if non-empty else the participant list), and emits steps: `sequential` -> one `ActivationStep` per participant with `mode="sequential"`; `simultaneous` -> one `ActivationStep` with all participants and `mode="simultaneous"`; every step carries `round_index`
    - In `schedule`, when `protocol.schedule is not None`, validate each `RoundSpec`'s refs against the graph, iterate the schedule emitting one group per `RoundSpec` with increasing `round_index`, and return the flat plan; when `None`, keep the existing uniform dispatch unchanged
    - Preserve purity: no model calls, no mutation of `protocol` / `graph` / `nodes`
    - _Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 3.8, 3.9, 3.10, 3.11, 4.1, 4.2, 4.3, 4.4, 4.5, 6.1, 6.2_

  - [x] 2.2 Make `schedule_by_round` group the scheduled plan by RoundSpec
    - Update `schedule_by_round` so that when `protocol.schedule` is set the grouping length is `len(protocol.schedule)` (one group per `RoundSpec`) rather than `protocol.max_rounds`; keep the uniform path (`schedule is None`) producing exactly `max_rounds` groups as today
    - _Requirements: 2.1, 3.1, 3.2_

  - [x] 2.3 Write unit tests for the uniform path byte-identity
    - Pin the pre-feature scheduler output for the existing protocol fixtures (sequential/simultaneous/hybrid, fixed/randomized) and assert `schedule` and `schedule_by_round` with `schedule=None` match the pinned legacy output exactly (participant set, ordering, per-round assignment)
    - _Requirements: 2.1, 2.2, 2.3_

  - [x] 2.4 Write unit tests for the scheduled path scenarios
    - Table-driven cases: moderator-solo opening round, two rounds with different `fixed` orders, a partial-participation subset, sequential-then-simultaneous progression, and a terminal judges-only round; assert round count, each step's `round_index`, `mode`, and active set
    - _Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 3.8, 3.9, 4.1, 4.2, 4.3, 4.4, 4.5_

  - [x] 2.5 Write property test for backward-compatibility identity
    - **Property 1: Backward compatibility (identity)**
    - **Validates: Requirements 2.1, 2.2**

  - [x] 2.6 Write property test for round count matching the schedule
    - **Property 2: Round count matches the schedule**
    - **Validates: Requirements 3.1**

  - [x] 2.7 Write property test for round-index integrity
    - **Property 3: Round index integrity**
    - **Validates: Requirements 3.2**

  - [x] 2.8 Write property test for step invariants
    - **Property 4: Step invariants preserved**
    - **Validates: Requirements 3.10, 3.11**

  - [x] 2.9 Write property test for reference soundness
    - **Property 5: Reference soundness**
    - **Validates: Requirements 7.1**

  - [x] 2.10 Write property test for participant containment
    - **Property 6: Participant containment**
    - **Validates: Requirements 3.3, 3.4**

  - [x] 2.11 Write property test for scheduler purity
    - **Property 9: Purity**
    - **Validates: Requirements 6.1, 6.2**

- [x] 3. Checkpoint - Ensure schema and scheduler tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 4. Generalize orchestrator early termination into a StopCondition evaluator
  - [x] 4.1 Replace the consensus-only stop gate with `_should_stop_after_round`
    - In `backend/mad/engine/orchestrator.py`, add `_should_stop_after_round(config, round_index, transcript) -> bool` that reads `config.interaction.protocol.stop`:
      - Return `False` when `round_index + 1 < stop.min_rounds`
      - `mode == "never"` -> always `False`
      - `mode == "consensus"` -> probe the round's debater outputs via `resolve_agreement`; `True` iff `undecided` is `False` (the current consensus probe, honoring `exit_nodes` as today)
      - `mode == "authority_finalize"` -> `True` iff the deciding judge/moderator output resolves confidently (or emits the finalize signal, e.g. structured `finalize: true`)
      - When `stop is None` and `agreement.resolution == "consensus"`, behave identically to the legacy `_CONSENSUS_STOP_RESOLUTIONS` probe; when `stop is None` and resolution is not consensus, never stop early
      - Swallow any probe exception and return `False` (do not stop)
    - Rewire `_run_rounds_and_agreement` to call `_should_stop_after_round(config, round_index, transcript)` in place of the existing `_should_stop_after_round(config.agreement, transcript, config)` call; remove/replace the `_CONSENSUS_STOP_RESOLUTIONS` gate accordingly and keep `transcript.rounds` recording the executed count
    - Reuse `resolve_agreement` for the probe; do not reimplement agreement logic
    - _Requirements: 4.6, 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.7, 5.8, 6.3, 8.1_

  - [x] 4.2 Write unit tests for the stop-condition evaluator
    - `never` runs the full horizon; `consensus` stops exactly where the legacy probe did; `authority_finalize` stops on a confident judge decision and on an explicit finalize signal; `min_rounds` floor respected; probe exception is swallowed (no stop); executed-round count recorded on early stop
    - _Requirements: 4.6, 5.1, 5.2, 5.3, 5.4, 5.5, 5.7, 5.8, 8.1_

  - [x] 4.3 Write property test for the early-stop floor
    - **Property 7: Early-stop floor**
    - **Validates: Requirements 5.1**

  - [x] 4.4 Write property test for consensus-default equivalence
    - **Property 8: Consensus-default equivalence**
    - **Validates: Requirements 5.6**

- [x] 5. Integration and persistence verification
  - [x] 5.1 Write an end-to-end integration test with a MockModelClient
    - Drive `run_debate` over a scheduled config (moderator-first opening, sequential then simultaneous debate, terminal judges, `stop.mode="consensus"`) with a mock registry; assert per-round transcript messages match the schedule, the early stop fires when mock debaters agree, a skipped failing turn does not abort the run, and the final `AgreementResult` comes from the judge stage
    - _Requirements: 4.1, 4.4, 4.5, 4.6, 5.3, 8.2, 8.3_

  - [x] 5.2 Write a persistence round-trip test proving no migration is needed
    - Round-trip a scheduled `MADConfig` through the `config_snapshot` serialization used by `backend/app/db/models.py` / `backend/app/jobs/runner.py`; assert the deserialized `Protocol`'s `schedule`, `stop`, `mechanism`, `max_rounds`, `ordering`, `order`, and `phases` equal the original and that no migration step runs (persistence and runner code remain unchanged)
    - _Requirements: 2.5, 2.6_

- [x] 6. Checkpoint - Ensure all backend tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 7. Add the Stages timeline panel to the Visual Designer
  - [x] 7.1 Discover the designer conventions and schedule/stop state wiring
    - Read `frontend/src/features/designer/DesignerPage.tsx`, `designerStore.ts`, `interactionStore.ts`, `participantScope.ts`, and the `panels/` directory to identify where `interaction.protocol` is edited, how participant node ids are read from the canvas, and how field-level validation errors are surfaced; record the exact files/components to add or modify (no behavioural change in this task)
    - _Requirements: 9.7, 9.12_

  - [x] 7.2 Implement the Stages panel store/model for schedule and stop
    - Add the state and update actions (in the designer store or a new panel module per 7.1) that read/write only `interaction.protocol.schedule` and `interaction.protocol.stop`: add/remove/reorder stage cards (reorder = round reorder), edit a card's `mechanism` / `participants` / `order` / `stop_hint`, and set `stop.mode` with an integer `stop.min_rounds >= 1`
    - Uniform<->Custom toggle: switching to Custom seeds `schedule` with one `RoundSpec` mirroring the current uniform protocol and changes no other field; switching to Uniform sets `schedule` to `null`; an empty timeline emits `schedule: null`
    - When a participant node is deleted from the canvas, prune its id from every stage card's `participants` and `order` while retaining the card
    - Never modify the topology canvas, graph edges, participant definitions, or `UiLayout`
    - _Requirements: 9.2, 9.3, 9.4, 9.5, 9.6, 9.8, 9.9, 9.10, 9.11, 9.12, 9.13_

  - [x] 7.3 Implement the Stages panel UI and wire it into the designer
    - Render `protocol.schedule` as an ordered list of stage cards (one per `RoundSpec`) with mechanism selector, participant chips populated from the canvas node ids, intra-card drag-to-reorder (writes `order`), a "may finalize here" checkbox (`stop_hint`), a "Stop when…" control binding `stop.mode`, and a numeric earliest-round control binding `stop.min_rounds`; surface Config_Validator field-level errors on the offending card while retaining in-progress edits; mount the panel in `DesignerPage.tsx` without altering the topology canvas
    - _Requirements: 9.1, 9.3, 9.4, 9.5, 9.6, 9.7, 9.11, 9.14_

  - [x] 7.4 Write front-end tests for the Stages panel
    - Test card render/reorder, per-card edits, Uniform<->Custom seeding and reset-to-null, empty-timeline null emission, canvas node-delete pruning, chips sourced from canvas nodes, stop control writes, validation-error surfacing with edits retained, and that no write touches edges/participants/`UiLayout`
    - _Requirements: 9.1, 9.2, 9.3, 9.4, 9.5, 9.6, 9.7, 9.8, 9.9, 9.10, 9.11, 9.12, 9.13, 9.14_

- [x] 8. Final checkpoint - Ensure all tests pass
  - Ensure all backend and front-end tests pass, ask the user if questions arise.

## Notes

- Tasks marked with `*` are optional (tests) and can be skipped for a faster MVP, but the backend engine, validators, and their verification are the core of this feature and should not be deferred in practice.
- The entire front-end epic (task 7) is additive and isolated to the Stages panel; it can be sequenced after the backend lands and treated as optional for a backend-only milestone.
- Each task references specific requirement acceptance criteria for traceability; property-test tasks name the design's Correctness Properties (1-9).
- `backend/app/db/models.py` and `backend/app/jobs/runner.py` are intentionally NOT modified; task 5.2 verifies the artifact round-trips verbatim.
- Checkpoints ensure incremental validation at each layer boundary.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2", "1.3"] },
    { "id": 2, "tasks": ["2.1"] },
    { "id": 3, "tasks": ["2.2", "2.3", "2.4", "2.5", "2.6", "2.7", "2.8", "2.9", "2.10", "2.11"] },
    { "id": 4, "tasks": ["4.1"] },
    { "id": 5, "tasks": ["4.2", "4.3", "4.4", "5.1", "5.2"] },
    { "id": 6, "tasks": ["7.1"] },
    { "id": 7, "tasks": ["7.2"] },
    { "id": 8, "tasks": ["7.3"] },
    { "id": 9, "tasks": ["7.4"] }
  ]
}
```
