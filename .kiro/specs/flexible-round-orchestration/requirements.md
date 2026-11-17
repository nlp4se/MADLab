# Requirements Document

## Introduction

The MAD engine currently schedules an identical activation plan for every round: the same participants act, in the same order, with the same mechanism (`sequential` / `simultaneous` / `hybrid`). This covers the common case but cannot express a moderator-only opening round, per-round reordering, partial participation, a sequential-then-parallel progression, or a terminal judging stage.

This feature adds an optional, additive per-round schedule to the `Protocol` model — `Protocol.schedule: list[RoundSpec] | None` — plus an optional `Protocol.stop: StopCondition | None` that generalizes today's consensus-only early stop. When both fields are absent (the default), behaviour is identical to today: no schema version bump, no persistence migration, and existing `config_snapshot` payloads remain valid. When a schedule is present, each `RoundSpec` declares its own mechanism, ordering, participant subset, explicit order, and an optional early-finalize hint. Scheduling stays pure in `protocol.py`; early termination is owned by `orchestrator.py` and reuses `resolve_agreement`. The Visual Designer gains a Stages timeline panel that edits only `protocol.schedule` / `protocol.stop`, leaving the topology canvas and `UiLayout` untouched.

These requirements are derived from the approved design document and are written so that the design's **Validates: Requirements X.Y** references map directly to the acceptance criteria below.

## Glossary

- **MAD_Engine**: The multi-agent debate engine comprising the pure scheduler (`mad/engine/protocol.py`), the orchestrator (`mad/engine/orchestrator.py`), and the agreement resolver (`mad/engine/agreement.py`).
- **Scheduler**: The pure component `mad/engine/protocol.py` that derives the activation plan from a `Protocol`, specifically the functions `schedule` and `schedule_by_round`.
- **Orchestrator**: The component `mad/engine/orchestrator.py` that executes activation steps, performs model calls, and owns early termination via `run_debate`.
- **Protocol**: The configuration model in `mad/taxonomy/schema.py` describing debate orchestration (`mechanism`, `max_rounds`, `ordering`, `order`, `phases`, and the new `schedule` and `stop` fields).
- **RoundSpec**: A new nested model declaring, for one round, a `mechanism`, `ordering`, `participants`, explicit `order`, a `stop_hint`, and an optional `label`.
- **StopCondition**: A new model on `Protocol` declaring the early-termination `mode` (`never` / `consensus` / `authority_finalize`) and a `min_rounds` floor.
- **ActivationStep**: An engine value describing, for one step, the `round_index`, the active node ids, and the `mode` (`sequential` or `simultaneous`).
- **DebateGraph**: The participant graph whose nodes are the valid participant ids a `RoundSpec` may reference.
- **Activation_Plan**: The output of the Scheduler — either a flat `list[ActivationStep]` (from `schedule`) or a per-round `list[list[ActivationStep]]` (from `schedule_by_round`).
- **Legacy_Scheduler**: The pre-feature scheduling behaviour that produces `max_rounds` uniform rounds.
- **Legacy_Consensus_Stop**: The pre-feature early-stop probe that stops after a round when the round's debater outputs resolve to a confident consensus decision.
- **Config_Validator**: The `MADConfig` model validators in `mad/taxonomy/schema.py` that check cross-field references (mirroring `_check_order_and_phase_refs` and `_check_io_nodes`).
- **Stages_Panel**: The new front-end Stages timeline panel in the Visual Designer that edits `protocol.schedule` and `protocol.stop`.
- **Topology_Canvas**: The existing React Flow canvas that renders the participant graph, IO connectors, and `UiLayout`.
- **UiLayout**: The front-end layout model holding node positions and edge bends.

## Requirements

### Requirement 1: Optional additive schedule and stop fields

**User Story:** As a debate protocol author, I want an optional per-round schedule and an optional stop condition on the Protocol, so that I can describe non-uniform debates without changing any existing configuration.

#### Acceptance Criteria

1. THE Protocol SHALL expose an optional field `schedule` of type `list[RoundSpec] | None` that defaults to `None`.
2. THE Protocol SHALL expose an optional field `stop` of type `StopCondition | None` that defaults to `None`.
3. WHEN a Protocol is deserialized from an artifact that omits `schedule` and `stop`, THE Protocol SHALL set `schedule` to `None` and `stop` to `None` without raising an error.
4. THE RoundSpec SHALL declare the fields `mechanism`, `ordering`, `participants`, `order`, `stop_hint`, and `label`.
5. THE RoundSpec SHALL restrict `mechanism` to the values `sequential` and `simultaneous`.
6. THE RoundSpec SHALL restrict `ordering` to the values `fixed` and `randomized`.
7. THE StopCondition SHALL restrict `mode` to the values `never`, `consensus`, and `authority_finalize`, with a default of `consensus`.
8. THE StopCondition SHALL provide an integer `min_rounds` field with a default value of `1` and a minimum allowed value of `1`.
9. IF a RoundSpec is deserialized with a `mechanism` value other than `sequential` or `simultaneous`, or an `ordering` value other than `fixed` or `randomized`, THEN THE Protocol SHALL reject the artifact and return a validation error indicating the invalid field and its allowed values, without constructing the Protocol.
10. IF a StopCondition is deserialized with a `mode` value other than `never`, `consensus`, or `authority_finalize`, or a `min_rounds` value less than `1`, THEN THE Protocol SHALL reject the artifact and return a validation error indicating the invalid field and its allowed values, without constructing the Protocol.

### Requirement 2: Backward-compatible uniform scheduling

**User Story:** As an existing user, I want configurations without a schedule or stop to behave exactly as before, so that upgrading introduces no behavioural or data changes.

#### Acceptance Criteria

1. WHEN `schedule_by_round` is called with a Protocol whose `schedule` is `None`, THE Scheduler SHALL produce an Activation_Plan whose activated participant set, activation ordering, and per-round assignments are identical to the Legacy_Scheduler output for the same inputs.
2. WHEN `schedule` is called with a Protocol whose `schedule` is `None`, THE Scheduler SHALL produce an Activation_Plan whose activated participant set, activation ordering, and per-round assignments are identical to the Legacy_Scheduler output for the same inputs.
3. WHILE `schedule` is `None`, THE MAD_Engine SHALL apply the `mechanism`, `max_rounds`, `ordering`, `order`, and `phases` fields as the sole determinants of scheduling behaviour, ignoring the `schedule` and `stop` fields.
4. THE MAD_Engine SHALL expose the `schedule` and `stop` fields while leaving the configuration schema version value unchanged from the value in effect before these fields were introduced.
5. WHEN a configuration persisted before the `schedule` and `stop` fields existed is loaded, THE MAD_Engine SHALL read it successfully without executing any persistence migration step and SHALL treat absent `schedule` and `stop` values as `None`.
6. WHEN a scheduled Protocol is written to and then read back from a `config_snapshot` payload, THE MAD_Engine SHALL deserialize a Protocol whose `schedule`, `stop`, `mechanism`, `max_rounds`, `ordering`, `order`, and `phases` fields are equal to those of the originally written Protocol.

### Requirement 3: Per-round scheduling from RoundSpec

**User Story:** As a debate protocol author, I want each round to declare its own participants, ordering, and mechanism, so that rounds can differ from one another.

#### Acceptance Criteria

1. WHEN `schedule_by_round` is called with a Protocol whose `schedule` is a non-empty list, THE Scheduler SHALL return an Activation_Plan containing exactly one round group per RoundSpec in `schedule`, in the same order as the RoundSpecs appear in `schedule`.
2. WHEN the Scheduler expands round group `i` (0-indexed), THE Scheduler SHALL set the `round_index` of every ActivationStep in that group to `i`.
3. WHERE a RoundSpec declares a non-empty `participants` list, THE Scheduler SHALL restrict that round's active nodes to the declared participants and to no other DebateGraph node.
4. WHERE a RoundSpec declares an empty `participants` list, THE Scheduler SHALL use all DebateGraph nodes as that round's participants.
5. WHERE a RoundSpec has `mechanism` equal to `sequential`, THE Scheduler SHALL emit one ActivationStep per participant, in that round's resolved participant order, each ActivationStep having `mode` equal to `sequential` and exactly one active node.
6. WHERE a RoundSpec has `mechanism` equal to `simultaneous`, THE Scheduler SHALL emit a single ActivationStep with `mode` equal to `simultaneous` whose active nodes are all of that round's participants in that round's resolved participant order.
7. WHERE a RoundSpec has `ordering` equal to `fixed` and a non-empty `order`, THE Scheduler SHALL set that round's resolved participant order to the sequence given by `order`.
8. WHERE a RoundSpec has `ordering` equal to `fixed` and an empty `order`, THE Scheduler SHALL set that round's resolved participant order to the declaration order of that round's participant set.
9. WHERE a RoundSpec has `ordering` equal to `randomized`, THE Scheduler SHALL set that round's resolved participant order to a seeded permutation of that round's participant set that is identical across repeated runs given the same seed and participant set.
10. THE Scheduler SHALL ensure every ActivationStep with `mode` equal to `sequential` has exactly one active node.
11. THE Scheduler SHALL ensure every ActivationStep with `mode` equal to `simultaneous` has at least one active node.

### Requirement 4: Supported orchestration scenarios

**User Story:** As a debate designer, I want to express the common non-uniform debate patterns, so that moderators, debaters, and judges can act in the structure a debate requires.

#### Acceptance Criteria

1. WHERE the first RoundSpec declares `participants` containing exactly one moderator node, THE Scheduler SHALL emit round group `0` whose only active node id across all its ActivationSteps is that moderator node.
2. WHERE two successive RoundSpecs each declare `ordering` equal to `fixed` with different non-empty `order` values, THE Scheduler SHALL order each round's participants according to that round's own `order` value independently of the other round's `order`.
3. WHERE a RoundSpec declares a non-empty `participants` subset whose size is smaller than the DebateGraph node count, THE Scheduler SHALL restrict that round's active node ids to exactly the declared subset and SHALL exclude every DebateGraph node not in that subset.
4. WHERE an earlier RoundSpec has `mechanism` equal to `sequential` and a later RoundSpec has `mechanism` equal to `simultaneous`, THE Scheduler SHALL emit the earlier round as one ActivationStep per participant each with `mode` equal to `sequential`, and SHALL emit the later round as a single ActivationStep with `mode` equal to `simultaneous`.
5. WHERE the terminal RoundSpec declares `participants` containing only judge nodes, THE Scheduler SHALL emit the final round group with active node ids restricted to exactly those judge nodes and no non-judge DebateGraph node.
6. WHEN `stop.mode` is not `never` and the stop criterion defined for that mode is met after a completed round `r` whose index is less than the last RoundSpec index, THE Orchestrator SHALL finalize the debate without executing any round group with index greater than `r`.

### Requirement 5: Generalized early termination

**User Story:** As a debate operator, I want a configurable stop condition that controls when a debate may finalize early, so that debates end on consensus, on an authority's decision, or only at the planned horizon.

#### Acceptance Criteria

1. WHEN `min_rounds` is `m` and round `r` completes with `r + 1 < m`, THE Orchestrator SHALL NOT stop after round `r`.
2. WHERE `stop.mode` is `never`, THE Orchestrator SHALL run every planned round and SHALL NOT terminate before the planned horizon.
3. WHERE `stop.mode` is `consensus`, WHEN a completed round at or beyond `min_rounds` has its debater outputs resolved by `resolve_agreement` to a decision whose `undecided` is false, THE Orchestrator SHALL stop after that round.
4. WHERE `stop.mode` is `authority_finalize`, WHEN a completed round at or beyond `min_rounds` has its deciding judge or moderator output resolved by `resolve_agreement` to a decision whose `undecided` is false, THE Orchestrator SHALL stop after that round.
5. WHERE `stop.mode` is `authority_finalize`, WHEN a completed round at or beyond `min_rounds` includes a deciding judge or moderator that emits an explicit finalize signal, THE Orchestrator SHALL stop after that round.
6. WHERE `stop` is `None` and the agreement resolution is `consensus`, THE Orchestrator SHALL apply early-termination behaviour identical to the Legacy_Consensus_Stop.
7. WHEN no early-stop criterion is met across all planned rounds, THE Orchestrator SHALL execute every planned round and then resolve the final agreement.
8. WHEN the Orchestrator stops after a round, THE Orchestrator SHALL record the number of executed rounds as the executed count rather than the planned horizon.

### Requirement 6: Engine purity

**User Story:** As a maintainer, I want scheduling to remain pure and model calls to stay in the orchestrator, so that the engine's layered design is preserved.

#### Acceptance Criteria

1. WHEN `schedule` or `schedule_by_round` executes, THE Scheduler SHALL perform zero model-provider invocations.
2. WHEN `schedule` or `schedule_by_round` executes, THE Scheduler SHALL return results without modifying any field, element, or nested attribute of the `protocol`, `graph`, or `nodes` inputs, such that each input is equal before and after execution.
3. WHEN evaluating a StopCondition, THE Orchestrator SHALL perform the early-stop probe by invoking `resolve_agreement` and SHALL NOT reimplement the agreement-resolution logic.

### Requirement 7: Schedule and stop validation

**User Story:** As a debate protocol author, I want invalid schedules and stop conditions rejected with clear errors, so that I cannot save or run a malformed configuration.

#### Acceptance Criteria

1. IF a RoundSpec `participants` or `order` entry references an id that is not an existing participant node, THEN THE Config_Validator SHALL raise a `ValueError` whose message identifies the 0-based stage index in `schedule` and the offending id, and the configuration SHALL NOT be saved or run.
2. IF a RoundSpec `order` is non-empty and is not a subset or permutation of that round's effective participant set, THEN THE Config_Validator SHALL raise a `ValueError` whose message identifies the stage index and the ids in `order` absent from the effective participant set.
3. IF `schedule` is set to a list containing zero entries, THEN THE Config_Validator SHALL raise a `ValueError` stating that `schedule` must be non-empty when set and that `null` denotes uniform rounds.
4. THE StopCondition SHALL require `min_rounds` to be an integer in the range `1` to `max_rounds` inclusive when `schedule` is `None`.
5. IF a `schedule` is present and `stop.min_rounds` exceeds the number of RoundSpec entries in `schedule`, THEN THE Config_Validator SHALL raise a `ValueError` whose message reports `stop.min_rounds` and the schedule entry count.
6. IF `schedule` is `None` and `stop.min_rounds` exceeds `max_rounds`, THEN THE Config_Validator SHALL raise a `ValueError` whose message reports `stop.min_rounds` and `max_rounds`.
7. IF a RoundSpec is given `coordinator` as an `ordering` value, THEN THE Config_Validator SHALL raise a `ValueError` indicating `coordinator` is unsupported for a RoundSpec and identifying the 0-based stage index.

### Requirement 8: Error handling and resilience

**User Story:** As a debate operator, I want runtime failures handled gracefully, so that a single failure does not abort an otherwise valid debate.

#### Acceptance Criteria

1. IF the early-stop probe raises an exception while evaluating a StopCondition, THEN THE Orchestrator SHALL treat the result as "do not stop" and continue to the next planned round.
2. IF an agent in a scheduled round fails after exhausting the configured retry attempts, THEN THE Orchestrator SHALL record a `TranscriptError` entry identifying the failed agent and the failure cause, skip that agent's turn, and continue the round with the remaining agents.
3. WHEN one or more agent turns in a scheduled round are skipped due to failure, THE Orchestrator SHALL continue the debate with the remaining planned rounds and the final agreement step rather than aborting solely because turns were skipped.
4. WHEN a Config_Validator raises a `ValueError` for a schedule or stop field, THE MAD_Engine SHALL surface the error as a field-level validation error through `validation_error_to_fields`, preserving the originating field path and the rejection reason.

### Requirement 9: Stages timeline panel

**User Story:** As a Visual Designer user, I want a Stages timeline panel to compose per-round schedules, so that I can author non-uniform debates without touching the topology graph.

#### Acceptance Criteria

1. THE Stages_Panel SHALL render the RoundSpecs of `protocol.schedule` as an ordered list of stage cards, one card per RoundSpec.
2. WHEN a user reorders the stage cards, THE Stages_Panel SHALL reorder the entries of `protocol.schedule` to match the card order.
3. WHEN a user edits a stage card's mechanism, THE Stages_Panel SHALL write that RoundSpec's `mechanism`.
4. WHEN a user edits a stage card's participants, THE Stages_Panel SHALL write that RoundSpec's `participants`.
5. WHEN a user edits a stage card's intra-card order, THE Stages_Panel SHALL write that RoundSpec's `order`.
6. WHEN a user toggles a stage card's finalize hint, THE Stages_Panel SHALL write that RoundSpec's `stop_hint`.
7. THE Stages_Panel SHALL populate participant chips from the participant node ids present on the Topology_Canvas.
8. WHEN a user switches from Uniform to Custom mode, THE Stages_Panel SHALL seed `protocol.schedule` with one RoundSpec mirroring the current uniform protocol and SHALL change no other configuration field.
9. WHEN a user switches from Custom to Uniform mode, THE Stages_Panel SHALL set `protocol.schedule` to `null`.
10. WHEN the timeline contains no stage cards, THE Stages_Panel SHALL emit `schedule` as `null`.
11. WHEN a user sets the stop control, THE Stages_Panel SHALL write `protocol.stop.mode` and an integer `protocol.stop.min_rounds` greater than or equal to `1`.
12. THE Stages_Panel SHALL write only `protocol.schedule` and `protocol.stop` and SHALL NOT modify the Topology_Canvas, graph edges, participant definitions, or UiLayout.
13. WHEN a participant node is deleted from the Topology_Canvas, THE Stages_Panel SHALL remove that node id from the `participants` and `order` of any stage card that references it and SHALL retain the affected stage card.
14. WHEN a schedule or stop write is rejected by the Config_Validator, THE Stages_Panel SHALL surface the field-level validation error and SHALL retain the user's in-progress edits.
