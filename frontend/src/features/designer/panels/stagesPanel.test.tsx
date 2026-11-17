import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactElement } from "react";

import { TaxonomyProvider } from "@/taxonomy/TaxonomyContext";
import { useDesignerStore } from "../designerStore";
import { StagesPanel } from "./StagesPanel";
import { SAMPLE_PROVIDERS, SAMPLE_TAXONOMY } from "./testFixtures";

/**
 * Stages timeline panel behaviour (task 7.4, Req 9.*). The panel edits ONLY
 * `interaction.protocol.schedule` / `.stop`; every test asserts the write
 * lands where expected and — for Req 9.12 — that the topology edges,
 * participant definitions, and `ui` layout are never touched.
 */

function stubFetch() {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      const payload = url.includes("/providers") ? SAMPLE_PROVIDERS : SAMPLE_TAXONOMY;
      return Promise.resolve(
        new Response(JSON.stringify(payload), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      );
    }),
  );
}

const NODES = [
  { id: "a", label: "Alpha", roles: ["debater"] },
  { id: "b", label: "Beta", roles: ["debater"] },
  { id: "c", label: "Gamma", roles: ["debater"] },
];

function seed(raw: Record<string, unknown> = {}, nodes: unknown[] = NODES) {
  useDesignerStore.getState().loadArtifact(1, {
    name: "Stages panel",
    participants: { nodes },
    interaction: { topology: { edges: [] } },
    ...raw,
  });
}

function renderUi(ui: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <TaxonomyProvider fallback={<div>loading</div>}>{ui}</TaxonomyProvider>
    </QueryClientProvider>,
  );
}

const state = () => useDesignerStore.getState();
const protocol = () => state().artifact!.interaction.protocol!;
const schedule = () => protocol().schedule;

/** An interaction block with a custom schedule (and optional protocol extras). */
function custom(
  specs: unknown[],
  protoExtras: Record<string, unknown> = {},
  topologyExtras: Record<string, unknown> = {},
) {
  return {
    interaction: {
      topology: { edges: [], ...topologyExtras },
      protocol: { ...protoExtras, schedule: specs },
    },
  };
}

beforeEach(() => {
  stubFetch();
  useDesignerStore.setState({
    artifact: null,
    layout: {},
    edgeBends: {},
    selection: null,
    dirty: false,
    validationErrors: [],
  });
});
afterEach(() => vi.restoreAllMocks());

describe("Uniform <-> Custom mode", () => {
  it("Uniform shows the note and the Custom toggle (Req 9.1 base)", async () => {
    seed();
    renderUi(<StagesPanel />);
    expect(await screen.findByTestId("stages-uniform-note")).toBeInTheDocument();
    expect(screen.getByTestId("stages-mode-uniform")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("stages-mode-custom")).toHaveAttribute("aria-pressed", "false");
    // No stage cards while uniform.
    expect(screen.queryByTestId("stages")).toBeNull();
  });

  it("switching to Custom seeds one RoundSpec mirroring the uniform protocol and changes nothing else (Req 9.8)", async () => {
    const user = userEvent.setup();
    seed({
      interaction: {
        topology: { edges: [] },
        protocol: { mechanism: "simultaneous", ordering: "randomized", order: ["c", "a"], max_rounds: 4 },
      },
    });
    renderUi(<StagesPanel />);
    await screen.findByTestId("stages-mode-custom");

    const before = structuredClone(protocol());
    await user.click(screen.getByTestId("stages-mode-custom"));

    // Exactly one stage mirroring the uniform mechanism / ordering / order.
    expect(schedule()).toEqual([
      {
        mechanism: "simultaneous",
        ordering: "randomized",
        participants: [],
        order: ["c", "a"],
        stop_hint: false,
      },
    ]);
    // No other protocol field changed.
    const { schedule: _s, ...afterRest } = protocol();
    const { schedule: _b, ...beforeRest } = before;
    void _s;
    void _b;
    expect(afterRest).toEqual(beforeRest);
  });

  it("hybrid uniform seeds a sequential stage (RoundSpec has no hybrid)", async () => {
    const user = userEvent.setup();
    seed({ interaction: { topology: { edges: [] }, protocol: { mechanism: "hybrid" } } });
    renderUi(<StagesPanel />);
    await user.click(await screen.findByTestId("stages-mode-custom"));
    expect(schedule()?.[0].mechanism).toBe("sequential");
  });

  it("switching back to Uniform sets schedule to null (Req 9.9)", async () => {
    const user = userEvent.setup();
    seed(custom([{ mechanism: "sequential", ordering: "fixed", participants: [], order: [] }]));
    renderUi(<StagesPanel />);
    await user.click(await screen.findByTestId("stages-mode-uniform"));
    expect(schedule()).toBeNull();
    expect(screen.getByTestId("stages-uniform-note")).toBeInTheDocument();
  });
});

describe("stage cards: render, reorder, per-card edits", () => {
  it("renders one card per RoundSpec (Req 9.1)", async () => {
    seed(
      custom([
        { mechanism: "sequential", ordering: "fixed", participants: [], order: [] },
        { mechanism: "simultaneous", ordering: "fixed", participants: ["a"], order: [] },
      ]),
    );
    renderUi(<StagesPanel />);
    expect(await screen.findAllByTestId("stage-card")).toHaveLength(2);
  });

  it("reorders cards via move up / down (Req 9.2)", async () => {
    const user = userEvent.setup();
    seed(
      custom([
        { mechanism: "sequential", ordering: "fixed", participants: ["a"], order: [] },
        { mechanism: "simultaneous", ordering: "fixed", participants: ["b"], order: [] },
      ]),
    );
    renderUi(<StagesPanel />);
    await screen.findAllByTestId("stage-card");

    // First card's up is disabled; move stage 2 up.
    expect(screen.getByRole("button", { name: "Move stage 1 up" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Move stage 2 up" }));
    expect(schedule()!.map((s) => s.participants)).toEqual([["b"], ["a"]]);

    // Move it back down.
    await user.click(screen.getByRole("button", { name: "Move stage 1 down" }));
    expect(schedule()!.map((s) => s.participants)).toEqual([["a"], ["b"]]);
  });

  it("edits a card's mechanism (Req 9.3)", async () => {
    const user = userEvent.setup();
    seed(custom([{ mechanism: "sequential", ordering: "fixed", participants: [], order: [] }]));
    renderUi(<StagesPanel />);
    await user.selectOptions(await screen.findByLabelText("Stage 1 mechanism"), "simultaneous");
    expect(schedule()![0].mechanism).toBe("simultaneous");
  });

  it("toggles a card's participants, sourced from the canvas (Req 9.4)", async () => {
    const user = userEvent.setup();
    seed(custom([{ mechanism: "sequential", ordering: "fixed", participants: [], order: [] }]));
    renderUi(<StagesPanel />);
    await user.click(await screen.findByRole("checkbox", { name: "Stage 1: Gamma" }));
    await user.click(screen.getByRole("checkbox", { name: "Stage 1: Alpha" }));
    // Participants kept in declaration order regardless of click order.
    expect(schedule()![0].participants).toEqual(["a", "c"]);

    // Unchecking removes it.
    await user.click(screen.getByRole("checkbox", { name: "Stage 1: Alpha" }));
    expect(schedule()![0].participants).toEqual(["c"]);
  });

  it("reorders the intra-card order (Req 9.5)", async () => {
    const user = userEvent.setup();
    seed(
      custom([
        { mechanism: "sequential", ordering: "fixed", participants: ["a", "b", "c"], order: ["a", "b", "c"] },
      ]),
    );
    renderUi(<StagesPanel />);
    await screen.findByTestId("stage-order");
    await user.click(screen.getByRole("button", { name: "Move Beta up in stage 1" }));
    expect(schedule()![0].order).toEqual(["b", "a", "c"]);
    await user.click(screen.getByRole("button", { name: "Move Beta down in stage 1" }));
    expect(schedule()![0].order).toEqual(["a", "b", "c"]);
  });

  it("toggles the finalize hint (Req 9.6)", async () => {
    const user = userEvent.setup();
    seed(custom([{ mechanism: "sequential", ordering: "fixed", participants: [], order: [], stop_hint: false }]));
    renderUi(<StagesPanel />);
    await user.click(await screen.findByRole("checkbox", { name: "Stage 1: may finalize here" }));
    expect(schedule()![0].stop_hint).toBe(true);
  });
});

describe("participant chips are sourced from canvas nodes (Req 9.7)", () => {
  it("renders one checkbox per canvas participant", async () => {
    seed(custom([{ mechanism: "sequential", ordering: "fixed", participants: [], order: [] }]));
    renderUi(<StagesPanel />);
    const card = (await screen.findAllByTestId("stage-card"))[0];
    const chips = within(card).getAllByTestId("stage-participant");
    expect(chips.map((c) => c.textContent)).toEqual(["Alpha", "Beta", "Gamma"]);
  });

  it("reflects a different canvas node set", async () => {
    seed(
      custom([{ mechanism: "sequential", ordering: "fixed", participants: [], order: [] }]),
      [...NODES, { id: "j", label: "Judy", roles: ["judge"] }],
    );
    renderUi(<StagesPanel />);
    expect(await screen.findByRole("checkbox", { name: "Stage 1: Judy" })).toBeInTheDocument();
  });
});

describe("empty timeline emits null (Req 9.10)", () => {
  it("removing the last stage sets schedule to null", async () => {
    const user = userEvent.setup();
    seed(custom([{ mechanism: "sequential", ordering: "fixed", participants: [], order: [] }]));
    renderUi(<StagesPanel />);
    await user.click(await screen.findByRole("button", { name: "Remove stage 1" }));
    expect(schedule()).toBeNull();
  });

  it("removing one of two leaves the remaining schedule", async () => {
    const user = userEvent.setup();
    seed(
      custom([
        { mechanism: "sequential", ordering: "fixed", participants: ["a"], order: [] },
        { mechanism: "simultaneous", ordering: "fixed", participants: ["b"], order: [] },
      ]),
    );
    renderUi(<StagesPanel />);
    await user.click(await screen.findByRole("button", { name: "Remove stage 1" }));
    expect(schedule()).toEqual([
      { mechanism: "simultaneous", ordering: "fixed", participants: ["b"], order: [] },
    ]);
  });
});

describe("stop controls (Req 9.11)", () => {
  it("writes stop.mode and an integer stop.min_rounds >= 1", async () => {
    const user = userEvent.setup();
    seed(custom([{ mechanism: "sequential", ordering: "fixed", participants: [], order: [] }]));
    renderUi(<StagesPanel />);

    await user.selectOptions(await screen.findByTestId("stop-mode"), "authority_finalize");
    expect(protocol().stop?.mode).toBe("authority_finalize");

    const minRounds = screen.getByTestId("stop-min-rounds");
    // Replace the whole field value (a numeric input: one change event).
    fireEvent.change(minRounds, { target: { value: "3" } });
    expect(protocol().stop?.min_rounds).toBe(3);
    expect(Number.isInteger(protocol().stop?.min_rounds)).toBe(true);

    // A non-integer is floored to an integer.
    fireEvent.change(minRounds, { target: { value: "2.9" } });
    expect(protocol().stop?.min_rounds).toBe(2);

    // A value below 1 is clamped to 1.
    fireEvent.change(minRounds, { target: { value: "0" } });
    expect(protocol().stop?.min_rounds).toBe(1);
  });
});

describe("canvas node delete prunes stage cards (Req 9.13)", () => {
  it("removes the node from participants and order but retains the card", async () => {
    seed(
      custom([
        { mechanism: "sequential", ordering: "fixed", participants: ["a", "b"], order: ["a", "b"] },
        { mechanism: "simultaneous", ordering: "fixed", participants: ["b", "c"], order: [] },
      ]),
    );
    renderUi(<StagesPanel />);
    await screen.findAllByTestId("stage-card");

    useDesignerStore.getState().removeNode("b");

    // Both cards retained; "b" dropped from participants and order everywhere.
    expect(schedule()).toEqual([
      { mechanism: "sequential", ordering: "fixed", participants: ["a"], order: ["a"] },
      { mechanism: "simultaneous", ordering: "fixed", participants: ["c"], order: [] },
    ]);
    expect(await screen.findAllByTestId("stage-card")).toHaveLength(2);
  });
});

describe("validation error surfacing retains in-progress edits (Req 9.14)", () => {
  it("a per-card path renders on the right card and the edit is retained", async () => {
    const user = userEvent.setup();
    seed(
      custom([
        { mechanism: "sequential", ordering: "fixed", participants: ["a", "b"], order: ["a", "b"] },
        { mechanism: "sequential", ordering: "fixed", participants: ["a", "c"], order: ["a", "c"] },
      ]),
    );
    renderUi(<StagesPanel />);

    // An in-progress edit on stage 1's order.
    await screen.findAllByTestId("stage-order");
    await user.click(screen.getByRole("button", { name: "Move Beta up in stage 1" }));
    expect(schedule()![0].order).toEqual(["b", "a"]);

    // A per-card validation error pinned to stage index 1 (0-based).
    useDesignerStore.getState().setValidationErrors([
      { field: "interaction.protocol.schedule.1.order", message: "order references an unknown id" },
    ]);

    const cards = await screen.findAllByTestId("stage-card");
    // Error renders on the second card only.
    expect(within(cards[1]).getByTestId("stage-order-error")).toHaveTextContent(
      "order references an unknown id",
    );
    expect(within(cards[0]).queryByTestId("stage-order-error")).toBeNull();
    // The in-progress edit is retained (artifact is untouched by validation).
    expect(schedule()![0].order).toEqual(["b", "a"]);
    // No panel-level root error for a per-card path.
    expect(screen.queryByTestId("stages-root-error")).toBeNull();
  });

  it("a card-level (non-order) path renders the card error", async () => {
    seed(custom([{ mechanism: "sequential", ordering: "fixed", participants: ["z"], order: [] }]));
    renderUi(<StagesPanel />);
    await screen.findAllByTestId("stage-card");
    useDesignerStore.getState().setValidationErrors([
      { field: "interaction.protocol.schedule.0", message: "stage 0 references unknown id 'z'" },
    ]);
    expect(await screen.findByTestId("stage-error")).toHaveTextContent(
      "stage 0 references unknown id 'z'",
    );
  });

  it("a root / empty-path message renders as the panel-level error Notice", async () => {
    seed(custom([{ mechanism: "sequential", ordering: "fixed", participants: [], order: [] }]));
    renderUi(<StagesPanel />);
    await screen.findByTestId("stages");
    useDesignerStore.getState().setValidationErrors([
      { field: "", message: "schedule must be non-empty when set; null denotes uniform rounds" },
    ]);
    expect(await screen.findByTestId("stages-root-error")).toHaveTextContent(
      "schedule must be non-empty when set",
    );
  });
});

describe("writes never touch edges / participants / ui (Req 9.12)", () => {
  it("a schedule write leaves topology edges, participants, and ui deeply unchanged", async () => {
    const user = userEvent.setup();
    seed(
      custom(
        [{ mechanism: "sequential", ordering: "fixed", participants: [], order: [] }],
        {},
        {
          edges: [{ source: "a", target: "b", directed: true }],
        },
      ),
    );
    // Give the artifact a ui layout so we can assert it is untouched.
    useDesignerStore.setState({
      artifact: {
        ...state().artifact!,
        ui: { nodes: { a: { x: 1, y: 2 } }, edges: { "a->b": { x: 3, y: 4 } } },
      },
    });
    renderUi(<StagesPanel />);
    await screen.findByTestId("stages");

    const edgesBefore = structuredClone(state().artifact!.interaction.topology.edges);
    const participantsBefore = structuredClone(state().artifact!.participants);
    const uiBefore = structuredClone(state().artifact!.ui);

    // A representative schedule write: toggle a participant, patch mechanism,
    // and set a stop field.
    await user.click(screen.getByRole("checkbox", { name: "Stage 1: Alpha" }));
    await user.selectOptions(screen.getByLabelText("Stage 1 mechanism"), "simultaneous");
    await user.selectOptions(screen.getByTestId("stop-mode"), "never");

    // The schedule/stop DID change...
    expect(schedule()![0].participants).toEqual(["a"]);
    expect(protocol().stop?.mode).toBe("never");
    // ...but edges, participants, and ui are deeply unchanged.
    expect(state().artifact!.interaction.topology.edges).toEqual(edgesBefore);
    expect(state().artifact!.participants).toEqual(participantsBefore);
    expect(state().artifact!.ui).toEqual(uiBefore);
  });
});
