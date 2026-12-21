import { describe, expect, it } from "vitest";
import type { TurnView } from "../api/types";
import { initialSize, panelReducer, previewText, type PanelState } from "./agentPanelModel";

// Floorplan S2 (#210, spec §2.5): the agent panel's four sizes and its automatic stretch.

const docked: PanelState = { size: "dock", auto: true, widenedBy: null };

describe("the agent panel's size", () => {
  it("stretches to Wide for a wide reply, never narrows on its own, and returns only after the next narrow reply", () => {
    let s = panelReducer(docked, { type: "reply", turnId: "t1", width: "wide", done: false });
    expect(s).toEqual({ size: "wide", auto: true, widenedBy: "t1" });
    // The same reply finishing narrow, or a pill that was never opened, changes nothing
    expect(panelReducer(s, { type: "reply", turnId: "t1", width: "dock", done: true })).toBe(s);
    expect(panelReducer({ ...docked, size: "pill" }, { type: "reply", turnId: "t1", width: "wide", done: true }).size).toBe("pill");
    // The owner sent the next message: its reply is narrow while streaming (wait), then done
    expect(panelReducer(s, { type: "reply", turnId: "t2", width: "dock", done: false })).toBe(s);
    s = panelReducer(s, { type: "reply", turnId: "t2", width: "dock", done: true });
    expect(s).toEqual(docked);
  });

  it("turns automatic stretching off on a manual resize, until the panel is closed", () => {
    // Stepping out of the Floor's way (a run chip, Review) is not the owner resizing it
    expect(panelReducer({ size: "wide", auto: true, widenedBy: "t1" }, { type: "uncover" })).toEqual(docked);
    let s = panelReducer(docked, { type: "resize", size: "wide" });
    expect(s).toEqual({ size: "wide", auto: false, widenedBy: null });
    s = panelReducer(panelReducer(s, { type: "resize", size: "dock" }), { type: "reply", turnId: "t1", width: "wide", done: true });
    expect(s.size).toBe("dock");
    s = panelReducer(s, { type: "close" });
    expect(s).toEqual({ size: "pill", auto: true, widenedBy: null });
    s = panelReducer(s, { type: "open" });
    expect(panelReducer(s, { type: "reply", turnId: "t2", width: "wide", done: false }).size).toBe("wide");
  });

  it("opens docked where the gutter is free or the old Chat link asked, else as the pill; a closed panel stays closed", () => {
    expect(initialSize({ stored: null, agentDock: false, roomy: true })).toBe("dock");
    expect(initialSize({ stored: null, agentDock: false, roomy: false })).toBe("pill");
    expect(initialSize({ stored: "pill", agentDock: false, roomy: true })).toBe("pill");
    expect(initialSize({ stored: "pill", agentDock: true, roomy: false })).toBe("dock");
  });
});

describe("the pill's preview", () => {
  it("reads the last reply as one line of plain words", () => {
    const turn = {
      role: "agent",
      surface: {
        envelope_seq: 1,
        surface_id: "s",
        message: {
          version: "1.0",
          updateComponents: {
            surfaceId: "s",
            components: [
              {
                id: "root",
                component: "Card",
                props: { title: "validate acme/connector" },
                children: [{ id: "m", component: "Markdown", props: { text: "## Plan\nI'd start **one run** for `acme/connector`:\n- [docs](https://x.dev) first" } }],
              },
            ],
          },
        },
      },
    } as unknown as TurnView;
    expect(previewText(turn)).toBe("Plan I'd start one run for acme/connector: docs first");
    expect(previewText({ ...turn, surface: null })).toBeNull();
  });
});
