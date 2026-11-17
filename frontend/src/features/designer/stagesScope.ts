/**
 * Stages timeline scope (task 7.2).
 *
 * Pure, immutable helpers (no store access) that compose a non-uniform
 * `protocol.schedule` and its `protocol.stop`. They take the artifact /
 * sub-objects and return new values, in the same style as `interactionScope.ts`
 * and `participantScope.ts`. The store writes the results through the existing
 * `updateProtocol({ schedule })` / `updateProtocol({ stop })` action, so every
 * edit touches ONLY `interaction.protocol` (Req 9.12).
 *
 * Mirrors the backend `RoundSpec` / `StopCondition` (`backend/mad/taxonomy/
 * schema.py`): a `RoundSpec` restricts `mechanism` to sequential / simultaneous
 * (no hybrid) and `ordering` to fixed / randomized (no coordinator); an empty
 * `participants` means "every participant"; a `schedule` of `null` denotes the
 * classic uniform rounds and `schedule == []` is invalid, so the designer emits
 * `null` for an empty timeline (Req 9.10).
 *
 * This module never imports from `interactionScope.ts` (the reverse direction
 * is one-way: `interactionScope.pruneProtocolRef` imports {@link pruneScheduleRef}
 * from here) to keep the canvas-node-delete integration free of import cycles.
 */
import type { ProtocolArtifact, RoundSpecArtifact, StopConditionArtifact } from "./artifact";

/** Move `list[index]` by `delta` places (clamped); returns a new list. */
export function moveItem<T>(list: T[], index: number, delta: number): T[] {
  if (index < 0 || index >= list.length) return list;
  const target = Math.max(0, Math.min(list.length - 1, index + delta));
  if (target === index) return list;
  const next = [...list];
  const [item] = next.splice(index, 1);
  next.splice(target, 0, item);
  return next;
}

/* -------------------------------- schedule -------------------------------- */

/**
 * Seed a schedule with ONE `RoundSpec` mirroring the current uniform protocol,
 * so switching Uniform -> Custom is non-destructive and reversible (Req 9.8).
 *
 * Mechanism mapping: the schedule's `RoundSpec` has no `hybrid` option, so a
 * `hybrid` uniform protocol is mapped to `sequential` (the closest single
 * mechanism; the hybrid phase structure is not representable in one RoundSpec
 * and is left for the user to express across multiple stage cards). A
 * sequential / simultaneous uniform protocol keeps its mechanism.
 *
 * Ordering mapping: `fixed` / `randomized` are kept; `coordinator` (under
 * development, no RoundSpec equivalent) maps to `fixed`.
 *
 * `participants` seeds to `[]` (= every participant) and `order` mirrors the
 * uniform `protocol.order` (empty = declaration order).
 */
export function uniformToSchedule(protocol: ProtocolArtifact | undefined): RoundSpecArtifact[] {
  const mechanism = protocol?.mechanism ?? "sequential";
  const ordering = protocol?.ordering ?? "fixed";
  return [
    {
      mechanism: mechanism === "simultaneous" ? "simultaneous" : "sequential",
      ordering: ordering === "randomized" ? "randomized" : "fixed",
      participants: [],
      order: Array.isArray(protocol?.order) ? [...protocol.order] : [],
      stop_hint: false,
    },
  ];
}

/** A fresh stage card with the RoundSpec defaults (sequential / fixed / all). */
export function newStage(): RoundSpecArtifact {
  return {
    mechanism: "sequential",
    ordering: "fixed",
    participants: [],
    order: [],
    stop_hint: false,
  };
}

/** The schedule with one stage appended. */
export function addStage(schedule: RoundSpecArtifact[]): RoundSpecArtifact[] {
  return [...schedule, newStage()];
}

/** The schedule with the stage at `index` removed (out-of-range = unchanged). */
export function removeStage(schedule: RoundSpecArtifact[], index: number): RoundSpecArtifact[] {
  if (index < 0 || index >= schedule.length) return schedule;
  return schedule.filter((_, i) => i !== index);
}

/** The schedule after moving the stage at `index` by `delta` places (reorder = round reorder). */
export function reorderStages(
  schedule: RoundSpecArtifact[],
  index: number,
  delta: number,
): RoundSpecArtifact[] {
  return moveItem(schedule, index, delta);
}

/** The schedule with `patch` shallow-merged into the stage at `index`. */
export function patchStage(
  schedule: RoundSpecArtifact[],
  index: number,
  patch: Partial<RoundSpecArtifact>,
): RoundSpecArtifact[] {
  if (index < 0 || index >= schedule.length) return schedule;
  return schedule.map((spec, i) => (i === index ? { ...spec, ...patch } : spec));
}

/**
 * Toggle a participant in a stage card, keeping the card's `participants` in
 * `declarationOrder` (the canvas node ids in order). When a participant is
 * removed it is also dropped from the card's `order` (an `order` entry that is
 * not in the participant set is invalid).
 */
export function toggleStageParticipant(
  spec: RoundSpecArtifact,
  id: string,
  checked: boolean,
  declarationOrder: string[],
): RoundSpecArtifact {
  const set = new Set(spec.participants ?? []);
  if (checked) set.add(id);
  else set.delete(id);
  const participants = declarationOrder.filter((x) => set.has(x));
  const order = (spec.order ?? []).filter((ref) => set.has(ref));
  return { ...spec, participants, order };
}

/** The stage card after moving `id` by `delta` places within its `order`. */
export function moveInStageOrder(
  spec: RoundSpecArtifact,
  id: string,
  delta: number,
): RoundSpecArtifact {
  const order = spec.order ?? [];
  const index = order.indexOf(id);
  if (index < 0) return spec;
  return { ...spec, order: moveItem(order, index, delta) };
}

/**
 * Drop a removed node id from every stage card's `participants` and `order`,
 * RETAINING the card even when it becomes empty (Req 9.13). An empty
 * `participants` means "every participant", so this never silently changes a
 * card's meaning the way dropping it would.
 */
export function pruneScheduleRef(
  schedule: RoundSpecArtifact[] | null | undefined,
  id: string,
): RoundSpecArtifact[] | null | undefined {
  if (!Array.isArray(schedule)) return schedule;
  return schedule.map((spec) => ({
    ...spec,
    participants: (spec.participants ?? []).filter((ref) => ref !== id),
    order: (spec.order ?? []).filter((ref) => ref !== id),
  }));
}

/** `[]` -> `null` so an empty timeline denotes uniform rounds (Req 9.10). */
export function emptyScheduleToNull(
  schedule: RoundSpecArtifact[] | null | undefined,
): RoundSpecArtifact[] | null {
  if (!Array.isArray(schedule) || schedule.length === 0) return null;
  return schedule;
}

/* ---------------------------------- stop ---------------------------------- */

export type StopMode = NonNullable<StopConditionArtifact["mode"]>;

/** Stop modes in schema order (the default is `consensus`). */
export const STOP_MODES: StopMode[] = ["never", "consensus", "authority_finalize"];

/** True when a custom schedule is active (non-empty list). */
export function isCustomSchedule(protocol: ProtocolArtifact | undefined): boolean {
  return Array.isArray(protocol?.schedule) && protocol.schedule.length > 0;
}

/**
 * The stop condition after a patch, clamping `min_rounds` to an integer >= 1
 * (Req 9.11). A missing current `stop` starts from the schema defaults
 * (`mode: "consensus"`, `min_rounds: 1`).
 */
export function patchStop(
  stop: StopConditionArtifact | null | undefined,
  patch: Partial<StopConditionArtifact>,
): StopConditionArtifact {
  const current: StopConditionArtifact = {
    mode: stop?.mode ?? "consensus",
    min_rounds: stop?.min_rounds ?? 1,
  };
  const next = { ...current, ...patch };
  if (patch.min_rounds !== undefined) {
    const n = Math.floor(Number(patch.min_rounds));
    next.min_rounds = Number.isFinite(n) && n >= 1 ? n : 1;
  }
  return next;
}
