# Design Document: Flexible Round Orchestration

## Overview

Today the MAD engine schedules an identical activation plan for every round: the same participants act, in the same order, with the same mechanism (`sequential` / `simultaneous` / `hybrid`). `schedule_by_round` in `mad/engine/protocol.py` lays out `max_rounds` copies of one uniform round, and `phases` (when present) repeat identically each round. This is the common case but cannot express a moderator-only opening round, per-round reordering, partial participation, a sequential-then-parallel progression, or a terminal judging stage.

This feature adds an **optional, additive per-round schedule** to the `Protocol` model: `Protocol.schedule: list[RoundSpec] | None`. When `schedule` is absent (the default), behaviour is byte-for-byte unchanged — existing configs stay valid with no schema version bump. When present, each `RoundSpec` declares its own mechanism, ordering, participant subset, and an optional per-round early-termination hint. Scheduling stays pure in `protocol.py` (it emits a non-uniform `ActivationStep` plan from the schedule); early termination is generalized in `orchestrator.py` from the current consensus-only stop into a config-expressible `StopCondition`. The front end gains a lightweight **Stages timeline panel** that composes the per-round schedule without touching the existing topology canvas or `UiLayout`.

The design is deliberately minimal: one new optional field on `Protocol`, one small nested model (`RoundSpec`), one new optional field describing when to stop (`Protocol.stop`), an extended-but-backward-compatible `schedule_by_round`, and a generalized orchestrator stop hook. No persistence change, no migration, no change to `Participants`, `Agreement`, `Topology`, `Transcript`, or the job runner contract.

## Architecture

The feature touches three existing layers and adds no new one. The engine's layered purity is preserved: the scheduler remains a pure function of the config, and the orchestrator remains the only module that performs model calls and owns early termination.

```mermaid
graph TD
    subgraph Config["MADConfig (mad/taxonomy/schema.py)"]
        P["Protocol<br/>+ schedule: list[RoundSpec] | None<br/>+ stop: StopCondition | None"]
        RS["RoundSpec (new, nested)<br/>mechanism / ordering / participants<br/>order / stop_hint"]
        P --> RS
    end

    subgraph Engine["Engine (pure except orchestrator)"]
        SCH["protocol.schedule_by_round()<br/>uniform plan (schedule=None)<br/>OR per-round plan (schedule set)"]
        ORC["orchestrator.run_debate()<br/>runs steps, evaluates StopCondition<br/>per round (generalized early stop)"]
        AGR["agreement.resolve_agreement()<br/>unchanged"]
    end

    subgraph Frontend["Visual Designer (React Flow)"]
        CANVAS["Topology canvas<br/>(unchanged, UiLayout unchanged)"]
        STAGES["Stages timeline panel (new)<br/>builds Protocol.schedule"]
    end

    P --> SCH
    P --> ORC
    SCH --> ORC
    ORC --> AGR
    STAGES --> P
    CANVAS --> P
```

### Where each concern lives

| Concern | Module | Change |
| --- | --- | --- |
| Per-round schedule declaration | `mad/taxonomy/schema.py` | Add `RoundSpec`, `StopCondition`; add optional `Protocol.schedule`, `Protocol.stop`; add ref validators |
| Non-uniform activation plan | `mad/engine/protocol.py` | `schedule`/`schedule_by_round` honor `protocol.schedule` when set; uniform path unchanged |
| Generalized early termination | `mad/engine/orchestrator.py` | Replace `_CONSENSUS_STOP_RESOLUTIONS` gate with a `StopCondition` evaluator; consensus stays the default |
| Per-round schedule authoring | frontend designer | New Stages panel editing `protocol.schedule`; canvas + `UiLayout` untouched |

## Sequence Diagram: A Non-Uniform Run

The example below shows a moderator-first solo round, a sequential debate round, a parallel debate round, and a terminal judge-consortium stage, with an early-finalize check after each round.

```mermaid
sequenceDiagram
    participant RUN as run_debate
    participant SCH as schedule_by_round
    participant STEP as _run_step (per ActivationStep)
    participant STOP as StopCondition eval
    participant AGR as resolve_agreement

    RUN->>SCH: schedule_by_round(protocol, graph, seed)
    SCH-->>RUN: [[mod], [d1,d2,d3 seq], [d1,d2,d3 sim], [judges]]

    Note over RUN: Round 0 — moderator alone
    RUN->>STEP: run moderator turn
    RUN->>STOP: should_stop(round 0)?
    STOP-->>RUN: no (opening round)

    Note over RUN: Round 1 — sequential debate
    RUN->>STEP: d1, then d2, then d3
    RUN->>STOP: should_stop(round 1)?
    STOP-->>RUN: no

    Note over RUN: Round 2 — parallel debate
    RUN->>STEP: d1, d2, d3 concurrently
    RUN->>STOP: should_stop(round 2)? consensus reached
    STOP-->>RUN: STOP (skip remaining rounds)

    RUN->>AGR: resolve_agreement(final outputs, judge_fn)
    AGR-->>RUN: AgreementResult (decision)
```

## Components and Interfaces

### Component 1: `RoundSpec` / `StopCondition` schema models (new)

**Purpose**: Carry the per-round orchestration overrides inside `Protocol`, additively.

**Responsibilities**:
- Declare, per round, the mechanism, ordering, participant subset, explicit order, and an optional stop hint.
- Declare, once, how/when the debate may terminate before `max_rounds`.
- Stay fully optional so a config without them is identical to today.

### Component 2: Protocol scheduler (`mad/engine/protocol.py`, extended)

**Purpose**: Turn the declarative protocol into the concrete `ActivationStep` plan `E(t)`.

**Interface** (extended, signatures unchanged):
```python
def schedule(protocol: Protocol, graph: DebateGraph,
             nodes: list[str] | None = None, *, seed: int | None = None) -> list[ActivationStep]: ...

def schedule_by_round(protocol: Protocol, graph: DebateGraph,
                      nodes: list[str] | None = None, *,
                      seed: int | None = None) -> list[list[ActivationStep]]: ...
```

**Responsibilities**:
- When `protocol.schedule is None`: current behaviour (uniform rounds) — unchanged code path.
- When `protocol.schedule` is set: emit one group of steps per `RoundSpec`, each expanded by that spec's own mechanism/ordering/participants. `max_rounds` becomes the length of the schedule (a derived invariant; see validation).
- Validate every `RoundSpec` participant/order ref against graph nodes, mirroring `_validate_known`.

### Component 3: Orchestrator early-termination hook (`mad/engine/orchestrator.py`, generalized)

**Purpose**: Decide, after each round, whether to stop before the planned horizon.

**Interface** (new internal helper replacing the `_CONSENSUS_STOP_RESOLUTIONS` gate):
```python
def _should_stop_after_round(config: MADConfig, round_index: int,
                             transcript: Transcript) -> bool: ...
```

**Responsibilities**:
- Evaluate the config's `StopCondition` (default: the current consensus-style probe) against the round's debater outputs.
- Preserve today's semantics exactly when no `stop` is configured and resolution is `consensus`.
- Never leak model calls into `protocol.py`; the stop probe reuses `resolve_agreement` as it does today.

### Component 4: Stages timeline panel (frontend, new)

**Purpose**: Let the user compose a per-round schedule intuitively.

**Responsibilities**:
- Render an ordered, horizontal list of **stage cards**, one per `RoundSpec`.
- Each card: pick mechanism (`sequential` / `simultaneous`), pick participants from the existing node set (chips), optionally reorder them (drag within the card), optionally mark "may finalize here".
- Add/remove/reorder stage cards (this is the schedule order = round order).
- A single "Stop when…" control binds `Protocol.stop` (never / consensus reached / judge-or-moderator finalizes).
- When the panel is empty (no stages added), emit `schedule: null` so the config stays in the classic uniform mode.
- Read node identities from the canvas; it never mutates the canvas, edges, or `UiLayout`.

## Data Models

### Model: `RoundSpec` (new, nested in `Protocol`)

```python
class RoundSpec(_Base):
    mechanism: Literal["sequential", "simultaneous"] = "sequential"
    ordering: Literal["fixed", "randomized"] = "fixed"
    participants: list[str] = Field(default_factory=list)   # empty = all nodes
    order: list[str] = Field(default_factory=list)          # explicit fixed order
    stop_hint: bool = False                                  # "may finalize after this round"
    label: Optional[str] = None                              # UI-only stage name
```

**Validation Rules**:
- `participants` and `order` entries MUST reference existing participant node ids (enforced by a new `MADConfig` validator mirroring `_check_order_and_phase_refs`).
- `ordering == "coordinator"` is intentionally **not** offered on `RoundSpec` (it is under development at the protocol level; keeping it out avoids a non-executable per-round path). A `RoundSpec` uses only `fixed` / `randomized`.
- `order`, when non-empty, must be a subset/permutation of the round's effective participant set.

### Model: `StopCondition` (new, on `Protocol`)

```python
class StopCondition(_Base):
    mode: Literal["never", "consensus", "authority_finalize"] = "consensus"
    min_rounds: int = Field(default=1, ge=1)   # never stop before this many rounds
```

**Semantics**:
- `never` — always run the full planned horizon (no early stop). Equivalent to today's vote/score behaviour.
- `consensus` — the current behaviour, generalized: after each round (>= `min_rounds`), probe the round's debater outputs; stop if a confident consensus-style decision is reached. This is the **default**, preserving today's consensus-only early stop.
- `authority_finalize` — stop early when a judge/moderator node in the round signals finalization (e.g. its structured output carries a `finalize: true` flag or the agreement probe resolves confidently via the deciding judge). Covers "a moderator/judge passes the final decision once consensus is reached."

### Model: `Protocol` (extended)

```python
class Protocol(_Base):
    mechanism: Literal["sequential", "simultaneous", "hybrid"] = "sequential"
    max_rounds: int = Field(default=1, ge=1)
    ordering: Literal["fixed", "randomized", "coordinator"] = "fixed"
    order: list[str] = Field(default_factory=list)
    phases: Optional[list[Phase]] = None
    # --- new, additive, both default None -> classic uniform behaviour ---
    schedule: Optional[list[RoundSpec]] = None
    stop: Optional[StopCondition] = None
```

**Backward-compatibility invariant**: a `Protocol` deserialized from an existing artifact has `schedule is None` and `stop is None`; both the scheduler and orchestrator then take exactly their current code paths. No `schema_version` bump.

## Key Functions with Formal Specifications

### Function 1: `schedule_by_round` (extended)

```python
def schedule_by_round(protocol, graph, nodes=None, *, seed=None) -> list[list[ActivationStep]]
```

**Preconditions**:
- `graph` is a valid `DebateGraph`; every id referenced by `protocol.order`, `protocol.phases`, and (new) every `RoundSpec.participants` / `RoundSpec.order` is a node of `graph`.
- If `protocol.schedule` is non-empty, each `RoundSpec` uses `ordering in {fixed, randomized}`.

**Postconditions**:
- If `protocol.schedule is None`: returns exactly today's result — a list of length `protocol.max_rounds`, each element the uniform round's steps. (No behavioural change.)
- If `protocol.schedule` is set: returns a list of length `len(protocol.schedule)`; element `i` holds the `ActivationStep`s produced by expanding `schedule[i]` with `round_index == i`.
- Every emitted `ActivationStep` satisfies its own invariants (`sequential` => exactly one active node; `simultaneous` => >= 1).
- Pure: no model calls, no mutation of inputs.

**Loop invariant** (per-round expansion): before emitting round `i`'s steps, all rounds `< i` have been emitted with strictly increasing `round_index`, so the orchestrator can iterate rounds in order.

### Function 2: `_should_stop_after_round` (generalized)

```python
def _should_stop_after_round(config, round_index, transcript) -> bool
```

**Preconditions**:
- `transcript` contains the completed round `round_index`'s debater messages.
- `config.agreement` and the optional `config.interaction.protocol.stop` are present.

**Postconditions**:
- Returns `False` when `round_index + 1 < stop.min_rounds` (respect the floor).
- For `mode == "never"`: always `False`.
- For `mode == "consensus"` (default): `True` iff resolving the round's debater outputs yields `undecided == False` under a consensus-style resolution — identical to today's probe.
- For `mode == "authority_finalize"`: `True` iff the deciding judge/moderator for the round resolves confidently (or emits the finalize signal).
- Never raises: a probe exception is swallowed and treated as "do not stop" (matches current behaviour).

### Function 3: `_expand_round_spec` (new private helper in `protocol.py`)

```python
def _expand_round_spec(spec: RoundSpec, graph: DebateGraph,
                       round_index: int, default_ids: list[str],
                       rng: random.Random | None) -> list[ActivationStep]
```

**Preconditions**: `spec` refs validated against `graph`; `default_ids` is the full participant universe (used when `spec.participants` is empty).

**Postconditions**: returns the steps for a single round: for `sequential`, one step per participant in the resolved order; for `simultaneous`, a single step with all participants. Ordering resolves like today's `_fixed_order` / randomized shuffle, scoped to the round's participant subset.

## Algorithmic Pseudocode

### Extended scheduling (replaces the uniform-only `schedule`)

```pascal
ALGORITHM schedule(protocol, graph, nodes, seed)
INPUT: protocol, graph, optional nodes, optional seed
OUTPUT: flat list of ActivationStep

BEGIN
  participant_ids <- nodes IF nodes <> null ELSE graph.nodes()
  VALIDATE all participant_ids are graph nodes

  IF protocol.schedule <> null THEN
    // --- NEW: non-uniform per-round path ---
    rng <- Random(seed)
    plan <- empty list
    FOR r FROM 0 TO length(protocol.schedule) - 1 DO
      spec <- protocol.schedule[r]
      VALIDATE spec.participants and spec.order against graph
      round_steps <- expandRoundSpec(spec, graph, r, participant_ids, rng)
      ASSERT every step in round_steps has round_index = r
      plan.appendAll(round_steps)
    END FOR
    RETURN plan
  ELSE
    // --- UNCHANGED: existing uniform mechanism dispatch ---
    RETURN scheduleUniform(protocol, graph, participant_ids, seed)
  END IF
END
```

```pascal
ALGORITHM expandRoundSpec(spec, graph, r, default_ids, rng)
BEGIN
  ids <- spec.participants IF non-empty ELSE default_ids

  IF spec.ordering = "randomized" THEN
    order <- shuffle(copy(ids), rng)
  ELSE  // "fixed"
    order <- spec.order IF non-empty ELSE ids
  END IF

  IF spec.mechanism = "sequential" THEN
    RETURN [ ActivationStep(r, (id,), "sequential") FOR id IN order ]
  ELSE  // "simultaneous"
    RETURN [ ActivationStep(r, tuple(order), "simultaneous") ]
  END IF
END
```

### Generalized orchestrator round loop (early termination)

```pascal
ALGORITHM runRoundsAndAgreement(config, plan_by_round, transcript, ...)
BEGIN
  executed <- 0
  FOR r FROM 0 TO length(plan_by_round) - 1 DO
    transcript.rounds <- r
    executed <- r + 1
    FOR each step IN plan_by_round[r] DO
      runStep(step, ...)          // unchanged: judges skipped in rounds
    END FOR

    // --- GENERALIZED early stop (was: consensus-resolution only) ---
    IF shouldStopAfterRound(config, r, transcript) THEN
      BREAK
    END IF
  END FOR
  transcript.rounds <- executed

  transcript.decision <- resolveFinalAgreement(config, ..., transcript)
END
```

## Example Usage

### Config JSON: moderator-first, sequential-then-parallel, terminal judges

```json
{
  "interaction": {
    "protocol": {
      "mechanism": "sequential",
      "max_rounds": 4,
      "schedule": [
        { "label": "Moderator opening", "mechanism": "sequential", "participants": ["mod"] },
        { "label": "Opening arguments", "mechanism": "sequential", "order": ["d1", "d2", "d3"] },
        { "label": "Rebuttal", "mechanism": "simultaneous", "participants": ["d1", "d2", "d3"], "stop_hint": true },
        { "label": "Judge consortium", "mechanism": "simultaneous", "participants": ["j1", "j2", "j3"] }
      ],
      "stop": { "mode": "consensus", "min_rounds": 2 }
    }
  },
  "agreement": { "authority": "judge_based", "resolution": "argument_evaluation" }
}
```

### Python: building and scheduling

```python
from mad.taxonomy.schema import Protocol, RoundSpec, StopCondition

protocol = Protocol(
    max_rounds=4,
    schedule=[
        RoundSpec(label="Moderator opening", participants=["mod"]),
        RoundSpec(label="Opening", mechanism="sequential", order=["d1", "d2", "d3"]),
        RoundSpec(label="Rebuttal", mechanism="simultaneous",
                  participants=["d1", "d2", "d3"], stop_hint=True),
        RoundSpec(label="Judges", mechanism="simultaneous",
                  participants=["j1", "j2", "j3"]),
    ],
    stop=StopCondition(mode="consensus", min_rounds=2),
)

plan = schedule_by_round(protocol, graph)   # 4 non-uniform rounds
# plan[0] == [ActivationStep(0, ("mod",), "sequential")]
# plan[1] == three sequential steps for d1, d2, d3
# plan[2] == one simultaneous step for (d1, d2, d3)
# plan[3] == one simultaneous step for (j1, j2, j3)  (judges resolve at agreement)
```

### Classic config (unchanged)

```python
# No schedule, no stop -> identical to today.
protocol = Protocol(mechanism="sequential", max_rounds=3, order=["d1", "d2"])
plan = schedule_by_round(protocol, graph)   # 3 uniform rounds, exactly as before
```

## Scenario Coverage

Each user scenario maps to a concrete mechanism in this design:

| User scenario | Mechanism in this design |
| --- | --- |
| Moderator intervenes alone before anyone else in a first round | First `RoundSpec` with `participants: ["mod"]` |
| Moderator decides a different order in different rounds | Per-round `RoundSpec.order` (each round its own order) |
| Moderator lets only some participants contribute | Per-round `RoundSpec.participants` subset |
| Some rounds sequential, later rounds parallel | `RoundSpec.mechanism` differs per round (`sequential` then `simultaneous`) |
| Consortium of judges assesses after N rounds then decides | A terminal `RoundSpec` listing judge nodes; judges resolve at the agreement step (`judge_based` / `hybrid`), consistent with the existing `_make_judge_fn` / consortium-of-judges = multiple judge nodes under `judge_based` |
| Iterations need not reach the maximum (finalize on consensus) | `StopCondition` (`consensus` default, or `authority_finalize`); generalizes today's consensus-only early stop |

## Front-End Design

The designer keeps its two concerns cleanly separated:

1. **Topology canvas (unchanged)** — the graph of *who can talk to whom* (`G=(V,E)`), Start/End IO connectors, and `UiLayout` positions/bends. No change; configs that do not use schedules look and behave exactly as today.

2. **Stages timeline panel (new)** — a horizontal strip of ordered stage cards expressing *who acts, when, how*, i.e. `Protocol.schedule`.

```mermaid
graph LR
    S0["Stage 1<br/>Moderator opening<br/>seq · [mod]"] --> S1["Stage 2<br/>Opening<br/>seq · d1,d2,d3"]
    S1 --> S2["Stage 3<br/>Rebuttal<br/>parallel · d1,d2,d3<br/>may finalize ✓"]
    S2 --> S3["Stage 4<br/>Judge consortium<br/>parallel · j1,j2,j3"]
```

**Interaction model (kept deliberately simple)**:
- A top-level toggle: *Uniform rounds* (classic, `schedule = null`) vs *Custom stages*. Switching to Custom seeds the timeline with one stage mirroring the current uniform protocol, so the switch is non-destructive and reversible.
- Each stage card: mechanism selector (two options), participant chips (multi-select from existing nodes), optional drag-to-reorder within the card (sets `order`), and a "may finalize here" checkbox (`stop_hint`).
- Stage reorder = round reorder (drag cards left/right).
- A single "Stop when…" dropdown binds `Protocol.stop.mode`; a numeric "earliest round" binds `min_rounds`.
- Participant chips reference node ids already on the canvas; deleting a node on the canvas prunes it from any stage (same cleanup posture as existing ref validation), and empty stages emit `schedule = null`.

This panel writes only `interaction.protocol.schedule` and `interaction.protocol.stop`. It never reads or writes `UiLayout`, edges, or participant definitions.

## Backward Compatibility, Migration, and Validation

**Backward compatibility**: Both new fields default to `None`. Pydantic deserialization of any existing artifact yields `schedule is None, stop is None`, and both the scheduler and orchestrator fall through to their current code paths. No existing config changes meaning; the uniform `mechanism` / `max_rounds` / `order` / `phases` fields are retained as the default.

**Migration**: None. No `schema_version` bump; no persistence schema change; `config_snapshot` payloads remain valid. A config authored with a schedule simply carries two extra optional keys.

**Validation rules** (new, mirroring the existing `_check_order_and_phase_refs` / `_check_io_nodes` validators on `MADConfig`):
- Every `RoundSpec.participants` and `RoundSpec.order` entry MUST reference an existing participant node id, else a `ValueError` with an actionable message.
- `RoundSpec.order`, when non-empty, MUST be a subset/permutation of that round's effective participant set.
- When `schedule` is set, `schedule` MUST be non-empty (an empty list is rejected; author `null` for classic mode) — matching the `entry_nodes`/`exit_nodes` "non-empty when set" rule.
- `StopCondition.min_rounds` MUST be `>= 1`; when a `schedule` is present it MUST NOT exceed `len(schedule)`.
- `RoundSpec` deliberately omits `coordinator` ordering, so no new under-development path is introduced.

## Alternatives Considered

**A. Generalize the existing `phases` list to vary per round.** Rejected: `phases` are defined as repeating *within* every round (`rounds × phases`), so overloading them to mean "per-round" would silently change the meaning of existing hybrid configs and require a version bump. A separate optional `schedule` is strictly additive and leaves `phases` semantics intact.

**B. A per-round override map keyed by round index (`{0: RoundSpec, 2: RoundSpec}`).** Rejected: sparse maps make "how many rounds are there?" ambiguous against `max_rounds`, and reordering/inserting rounds in the UI becomes error-prone. An ordered `list[RoundSpec]` makes the round count and order explicit and maps 1:1 to the Stages timeline.

**C. A full dynamic/coordinator engine (runtime model picks next speaker).** Rejected as out of scope: `coordinator` ordering is already the under-development hook for that, and it needs live model calls in the scheduler, breaking the pure-scheduler invariant. The chosen design keeps scheduling static and declarative while still covering every stated scenario.

**Chosen: optional additive `schedule: list[RoundSpec]` + `stop: StopCondition`** — minimal, backward-compatible, pure-scheduler-preserving, and 1:1 with an intuitive stages timeline.

## Correctness Properties

Stated as universal properties over configs and the derived plan; each is directly testable.

### Property 1: Backward compatibility (identity)
For every valid `Protocol p` with `p.schedule is None`, `schedule_by_round(p, graph, seed)` equals the pre-feature output exactly:
`∀ p, graph, seed. p.schedule = null ⟹ scheduleNew(p) = scheduleOld(p)`.

### Property 2: Round count matches the schedule
When a schedule is set, the plan has exactly one round group per `RoundSpec`:
`∀ p. p.schedule ≠ null ⟹ len(schedule_by_round(p, g)) = len(p.schedule)`.

### Property 3: Round index integrity
Every `ActivationStep` in group `i` carries `round_index = i`:
`∀ i, step ∈ plan[i]. step.round_index = i`.

### Property 4: Step invariants preserved
Every emitted step satisfies the existing `ActivationStep` contract:
`∀ step. (step.mode = "sequential" ⟹ len(step.active) = 1) ∧ (step.mode = "simultaneous" ⟹ len(step.active) ≥ 1)`.

### Property 5: Reference soundness
No step references a non-graph node:
`∀ step ∈ plan, id ∈ step.active. graph.has_node(id)`.

### Property 6: Participant containment
A round's active nodes are a subset of that round's declared (or default) participants:
`∀ i. nodes(plan[i]) ⊆ (schedule[i].participants = ∅ ? allNodes : schedule[i].participants)`.

### Property 7: Early-stop floor
No early stop occurs before `min_rounds`:
`∀ r. r + 1 < stop.min_rounds ⟹ ¬_should_stop_after_round(config, r, transcript)`.

### Property 8: Consensus-default equivalence
With no `stop` configured and `resolution = consensus`, the generalized stop matches today's probe:
`stop = null ∧ agreement.resolution = "consensus" ⟹ _should_stop_after_round ≡ legacyConsensusStop`.

### Property 9: Purity
`schedule` / `schedule_by_round` perform no model calls and do not mutate `protocol`, `graph`, or `nodes`.

## Error Handling

### Scenario 1: `RoundSpec` references an unknown node
**Condition**: `participants` or `order` contains an id not in `participants.nodes`.
**Response**: `MADConfig` model validator raises `ValueError` with an actionable message (e.g. `schedule round 2 participant 'dX' does not reference an existing participant node`), mirroring `_check_order_and_phase_refs`.
**Recovery**: Surfaced as a field error via `validation_error_to_fields`; the designer highlights the offending stage card. The config is not saved/run until fixed.

### Scenario 2: Empty `schedule` list
**Condition**: `schedule == []`.
**Response**: Validator rejects it (`schedule must be non-empty when set; use null for uniform rounds`), matching the `entry_nodes`/`exit_nodes` posture.
**Recovery**: The designer emits `schedule: null` when the timeline has no stage cards, so this state is unreachable from the UI; the rule guards hand-edited artifacts.

### Scenario 3: `min_rounds` exceeds the planned horizon
**Condition**: `stop.min_rounds > len(schedule)` (or `> max_rounds` in uniform mode).
**Response**: Validator raises `ValueError` so an unsatisfiable stop floor cannot silently disable early termination.
**Recovery**: The designer clamps the "earliest round" control to the stage count.

### Scenario 4: Stop probe raises during a run
**Condition**: `resolve_agreement` throws while probing round outputs for an early stop.
**Response**: `_should_stop_after_round` swallows the exception and returns `False` (do not stop) — identical to today's defensive probe. The run continues to the next planned round; the final agreement still runs normally.
**Recovery**: None needed; the behaviour degrades to "run the full horizon," never aborting the debate.

### Scenario 5: A scheduled round's model call fails
**Condition**: An agent in a `RoundSpec` step fails after retries.
**Response**: Unchanged engine behaviour — the orchestrator records a `TranscriptError` and skips that turn (per-instance isolation, Req 9.5/10.6). Non-uniform scheduling does not alter this path.
**Recovery**: The round proceeds with the remaining agents; the judge context notes the silent participant.

## Testing Strategy

### Unit Testing Approach
- **Scheduler, uniform path**: assert `schedule_by_round` output is byte-identical to the current output across the existing protocol fixtures (locks in Property 1).
- **Scheduler, scheduled path**: table-driven cases for each scenario (moderator-solo, per-round reorder, partial participation, sequential-then-parallel, terminal judges) asserting round count, `round_index`, mode, and active-set per round (Properties 2–6).
- **Validators**: reject unknown refs, empty `schedule`, out-of-range `min_rounds`; accept valid schedules and `null` (Error Handling 1–3).
- **Orchestrator stop hook**: `never` runs full horizon; `consensus` stops exactly when the legacy probe did; `authority_finalize` stops on a confident judge decision; `min_rounds` floor respected (Properties 7–8).

### Property-Based Testing Approach
Generate random valid `MADConfig`s (random node sets, random schedules drawn from those nodes) and assert the invariants hold for every generated plan:
- Property 1 (identity) by generating configs with `schedule=None` and diffing against a pinned legacy scheduler.
- Properties 3–6 (round-index integrity, step invariants, reference soundness, participant containment) over arbitrary schedules.
- Property 9 (purity) by asserting inputs are unchanged after scheduling.

**Property Test Library**: `hypothesis` (the backend is Python; `hypothesis` is the standard choice and matches the design.md PBT conventions elsewhere in this repo).

### Integration Testing Approach
- Run `run_debate` end-to-end with a `MockModelClient` registry over a scheduled config (moderator-first + terminal judges + `consensus` stop) and assert: the transcript's per-round messages match the schedule, the early stop fires when the mock debaters agree, and the final `AgreementResult` is produced by the judge stage.
- Round-trip a scheduled config through `config_snapshot` persistence to confirm no migration is needed and the artifact deserializes unchanged.

## Dependencies

No new runtime dependencies. The feature reuses: `pydantic` (schema models + validators), the existing `mad/engine/protocol.py` scheduler, `mad/engine/orchestrator.py` (early-stop probe via `resolve_agreement`), and the frontend's existing React Flow designer and node registry. Persistence (`app/db/models.py`) and the job runner (`app/jobs/runner.py`) are unchanged — they serialize the config artifact verbatim and call `run_debate` as before.
