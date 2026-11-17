import {
  ArrowDown,
  ArrowUp,
  CalendarClock,
  ListOrdered,
  Plus,
  Trash2,
} from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import type {
  MADArtifact,
  ProtocolArtifact,
  RoundSpecArtifact,
} from "../artifact";
import { useDesignerStore } from "../designerStore";
import { isCustomSchedule, moveInStageOrder, STOP_MODES } from "../stagesScope";
import { Field, FieldGroup, findError, Notice } from "./fields";

/**
 * Stages timeline panel (task 7.3, Req 9.*).
 *
 * Renders the optional non-uniform `protocol.schedule` as an ordered list of
 * stage cards (one per `RoundSpec`) plus the `protocol.stop` early-termination
 * controls. All edits go through the designer store's schedule/stop actions,
 * which write ONLY `interaction.protocol` (Req 9.12) — this panel never touches
 * the topology canvas, edges, participant definitions, or `UiLayout`. The
 * participant chips are sourced read-only from the canvas node ids (Req 9.7).
 *
 * Uniform <-> Custom: a uniform protocol (no schedule) shows a one-click switch
 * to Custom, which seeds a single `RoundSpec` mirroring the uniform settings;
 * switching back to Uniform clears the schedule to `null`.
 *
 * Validation: per-card Config_Validator errors render on the offending card via
 * {@link findError} over `interaction.protocol.schedule.<i>` (and nested
 * `.order`); cross-field validators may emit a root/empty-path message naming a
 * stage index, so any root-level schedule/stop error is also surfaced as a
 * panel-level error Notice. In-progress edits are retained because
 * `validationErrors` is separate from the artifact.
 */
export function StagesPanel() {
  const artifact = useDesignerStore((s) => s.artifact);
  if (!artifact) return null;
  return <StagesSection artifact={artifact} />;
}

/** Labels for the two schedule-level mechanisms (RoundSpec has no hybrid). */
const MECHANISM_LABELS: Record<NonNullable<RoundSpecArtifact["mechanism"]>, string> = {
  sequential: "Sequential (one at a time)",
  simultaneous: "Simultaneous (all at once)",
};

/** Labels for the stop modes. */
const STOP_MODE_LABELS: Record<(typeof STOP_MODES)[number], string> = {
  never: "Never (run the full schedule)",
  consensus: "Debaters reach consensus",
  authority_finalize: "A judge / moderator finalizes",
};

function StagesSection({ artifact }: { artifact: MADArtifact }) {
  const setCustomSchedule = useDesignerStore((s) => s.setCustomSchedule);
  const validationErrors = useDesignerStore((s) => s.validationErrors);

  const protocol: ProtocolArtifact = artifact.interaction.protocol ?? {};
  const custom = isCustomSchedule(protocol);
  const schedule = custom ? (protocol.schedule ?? []) : [];

  // Cross-field validators may emit a ROOT/empty-path error whose message names
  // the offending 0-based stage index; surface any such bare root-level
  // schedule/stop message as a panel-level error Notice (Req 9.14). Per-card
  // errors (paths pinned to a specific stage) stay on the card below.
  const rootLevelError = validationErrors.find(
    (e) =>
      e.field === "interaction.protocol.schedule" ||
      e.field === "interaction.protocol.stop" ||
      e.field === "interaction.protocol" ||
      e.field === "",
  )?.message;

  return (
    <FieldGroup
      title="Stages"
      tone="structured"
      icon={CalendarClock}
      hint="An optional per-round timeline. Uniform repeats the Protocol every round; Custom lets each round use its own mechanism, participants, and order."
    >
      <div className="flex items-center gap-2" role="group" aria-label="Schedule mode">
        <Button
          type="button"
          size="sm"
          variant={custom ? "outline" : "default"}
          aria-pressed={!custom}
          data-testid="stages-mode-uniform"
          onClick={() => setCustomSchedule(false)}
        >
          Uniform
        </Button>
        <Button
          type="button"
          size="sm"
          variant={custom ? "default" : "outline"}
          aria-pressed={custom}
          data-testid="stages-mode-custom"
          onClick={() => setCustomSchedule(true)}
        >
          Custom timeline
        </Button>
      </div>

      {rootLevelError ? (
        <Notice tone="error" testId="stages-root-error">
          {rootLevelError}
        </Notice>
      ) : null}

      {custom ? (
        <>
          <ol className="space-y-3" aria-label="Stages" data-testid="stages">
            {schedule.map((spec, i) => (
              <StageCard
                key={i}
                artifact={artifact}
                spec={spec}
                index={i}
                count={schedule.length}
              />
            ))}
          </ol>
          <AddStageButton />
          <StopControls artifact={artifact} />
        </>
      ) : (
        <p className="text-xs text-muted-foreground" data-testid="stages-uniform-note">
          Uniform rounds: every round runs the <strong>Protocol</strong> above.
          Switch to a custom timeline to vary the mechanism, participants, or
          order per round.
        </p>
      )}
    </FieldGroup>
  );
}

function AddStageButton() {
  const addStage = useDesignerStore((s) => s.addStage);
  return (
    <Button
      type="button"
      size="sm"
      variant="outline"
      data-testid="stages-add"
      onClick={() => addStage()}
    >
      <Plus className="size-3.5" aria-hidden />
      Add stage
    </Button>
  );
}

function StageCard({
  artifact,
  spec,
  index,
  count,
}: {
  artifact: MADArtifact;
  spec: RoundSpecArtifact;
  index: number;
  count: number;
}) {
  const reorderStages = useDesignerStore((s) => s.reorderStages);
  const removeStage = useDesignerStore((s) => s.removeStage);
  const patchStage = useDesignerStore((s) => s.patchStage);
  const toggleStageParticipant = useDesignerStore((s) => s.toggleStageParticipant);
  const validationErrors = useDesignerStore((s) => s.validationErrors);

  const nodes = artifact.participants.nodes;
  const labelOf = (id: string) => nodes.find((n) => n.id === id)?.label ?? id;
  const n = index + 1;
  const base = `interaction.protocol.schedule.${index}`;
  const cardError = findError(validationErrors, base);
  const orderError = findError(validationErrors, `${base}.order`);

  const participants = spec.participants ?? [];
  const mechanism = spec.mechanism ?? "sequential";
  // Explicit intra-round order; empty = the participant list's order (or all
  // participants when none are selected). Only show the order list when there
  // is an explicit order OR an effective participant set to order.
  const order = spec.order ?? [];

  return (
    <li
      className="space-y-3 rounded-md border p-3"
      data-testid="stage-card"
      data-stage-index={index}
    >
      <div className="flex items-center gap-1">
        <span className="flex size-5 shrink-0 items-center justify-center rounded-full bg-interaction text-[10px] font-bold text-white">
          {n}
        </span>
        <span className="flex-1 text-sm font-medium">Stage {n}</span>
        <Button
          type="button"
          size="icon"
          variant="ghost"
          className="h-7 w-7"
          aria-label={`Move stage ${n} up`}
          data-testid="stage-move-up"
          disabled={index === 0}
          onClick={() => reorderStages(index, -1)}
        >
          <ArrowUp className="size-3.5" aria-hidden />
        </Button>
        <Button
          type="button"
          size="icon"
          variant="ghost"
          className="h-7 w-7"
          aria-label={`Move stage ${n} down`}
          data-testid="stage-move-down"
          disabled={index === count - 1}
          onClick={() => reorderStages(index, 1)}
        >
          <ArrowDown className="size-3.5" aria-hidden />
        </Button>
        <Button
          type="button"
          size="icon"
          variant="ghost"
          className="h-7 w-7 text-muted-foreground hover:text-destructive"
          aria-label={`Remove stage ${n}`}
          data-testid="stage-remove"
          onClick={() => removeStage(index)}
        >
          <Trash2 className="size-3.5" aria-hidden />
        </Button>
      </div>

      {cardError ? (
        <p role="alert" className="text-xs text-destructive" data-testid="stage-error">
          {cardError}
        </p>
      ) : null}

      <Field label="Mechanism" htmlFor={`stage-${index}-mechanism`}>
        <Select
          id={`stage-${index}-mechanism`}
          aria-label={`Stage ${n} mechanism`}
          data-testid="stage-mechanism"
          value={mechanism}
          onChange={(e) =>
            patchStage(index, {
              mechanism: e.target.value as RoundSpecArtifact["mechanism"],
            })
          }
        >
          <option value="sequential">{MECHANISM_LABELS.sequential}</option>
          <option value="simultaneous">{MECHANISM_LABELS.simultaneous}</option>
        </Select>
      </Field>

      <fieldset className="space-y-1">
        <legend className="text-xs text-muted-foreground">
          Participants (none checked = every participant)
        </legend>
        {nodes.length === 0 ? (
          <p className="text-xs text-muted-foreground">
            No participants on the canvas yet.
          </p>
        ) : (
          nodes.map((node) => (
            <label
              key={node.id}
              className="flex items-center gap-2 text-sm"
              data-testid="stage-participant"
            >
              <input
                type="checkbox"
                className="size-4 rounded border-input"
                aria-label={`Stage ${n}: ${node.label}`}
                checked={participants.includes(node.id)}
                onChange={(e) =>
                  toggleStageParticipant(index, node.id, e.target.checked)
                }
              />
              {node.label}
            </label>
          ))
        )}
      </fieldset>

      {order.length > 0 ? (
        <Field
          label="Order"
          icon={ListOrdered}
          description="The speaking order within this stage."
        >
          {orderError ? (
            <p role="alert" className="text-xs text-destructive" data-testid="stage-order-error">
              {orderError}
            </p>
          ) : null}
          <ol className="space-y-1" aria-label={`Stage ${n} order`} data-testid="stage-order">
            {order.map((id, j) => {
              const label = labelOf(id);
              return (
                <li
                  key={id}
                  className="flex items-center gap-2 rounded-md border px-2 py-1 text-sm"
                  data-testid="stage-order-item"
                >
                  <span className="flex size-5 shrink-0 items-center justify-center rounded-full bg-muted text-[10px] font-bold">
                    {j + 1}
                  </span>
                  <span className="min-w-0 flex-1 truncate">{label}</span>
                  <Button
                    type="button"
                    size="icon"
                    variant="ghost"
                    className="h-7 w-7"
                    aria-label={`Move ${label} up in stage ${n}`}
                    data-testid="stage-order-up"
                    disabled={j === 0}
                    onClick={() => patchStage(index, moveInStageOrder(spec, id, -1))}
                  >
                    <ArrowUp className="size-3.5" aria-hidden />
                  </Button>
                  <Button
                    type="button"
                    size="icon"
                    variant="ghost"
                    className="h-7 w-7"
                    aria-label={`Move ${label} down in stage ${n}`}
                    data-testid="stage-order-down"
                    disabled={j === order.length - 1}
                    onClick={() => patchStage(index, moveInStageOrder(spec, id, 1))}
                  >
                    <ArrowDown className="size-3.5" aria-hidden />
                  </Button>
                </li>
              );
            })}
          </ol>
        </Field>
      ) : null}

      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          className="size-4 rounded border-input"
          data-testid="stage-stop-hint"
          aria-label={`Stage ${n}: may finalize here`}
          checked={spec.stop_hint ?? false}
          onChange={(e) => patchStage(index, { stop_hint: e.target.checked })}
        />
        May finalize here
      </label>
    </li>
  );
}

function StopControls({ artifact }: { artifact: MADArtifact }) {
  const updateStop = useDesignerStore((s) => s.updateStop);
  const validationErrors = useDesignerStore((s) => s.validationErrors);

  const stop = artifact.interaction.protocol?.stop ?? {};
  const mode = stop.mode ?? "consensus";
  const minRounds = stop.min_rounds ?? 1;
  const stopError = findError(validationErrors, "interaction.protocol.stop");

  return (
    <div className="space-y-3 rounded-md border bg-muted/30 p-3" data-testid="stages-stop">
      <Field label="Stop when…" htmlFor="stop-mode" error={stopError}>
        <Select
          id="stop-mode"
          data-testid="stop-mode"
          value={mode}
          onChange={(e) =>
            updateStop({ mode: e.target.value as NonNullable<typeof stop.mode> })
          }
        >
          {STOP_MODES.map((m) => (
            <option key={m} value={m}>
              {STOP_MODE_LABELS[m]}
            </option>
          ))}
        </Select>
      </Field>
      <Field
        label="Earliest round to stop"
        description="An early stop can only fire from this round onward."
        htmlFor="stop-min-rounds"
      >
        <Input
          id="stop-min-rounds"
          type="number"
          min={1}
          data-testid="stop-min-rounds"
          value={minRounds}
          onChange={(e) => updateStop({ min_rounds: Number(e.target.value) })}
        />
      </Field>
    </div>
  );
}
