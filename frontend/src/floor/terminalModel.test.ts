import { describe, expect, it } from "vitest";
import { fakeRunView } from "../api/fake/runView.fake";
import { CLOSE } from "../api/runTerminal";
import type { RunView } from "../api/types";
import { afterClose, nextSteps, PHASE_COPY, sshCommand, sshCommandOf, type TerminalPhase } from "./terminalModel";

// Open terminal (design 2026-12-23 "Edge cases", "UX"): what each of the relay's closes (#348)
// means, the words and next step for every state, and the SSH command.

type Offer = NonNullable<RunView["terminal"]>;
const offer: Offer = {
  can_open: true,
  blocked_reason: null,
  path: "omni",
  can_take_control: true,
  shared_sandbox: false,
  sandbox_id: null,
  control_blocked_reason: null,
};
const withSandboxId = (sandbox_id: string | null) => fakeRunView({ terminal: { ...offer, sandbox_id } });

describe("Open terminal's model", () => {
  it("reads each close: expiry reconnects at once, starting and drops later, every refusal says why", () => {
    expect(afterClose(CLOSE.expired)).toEqual({ phase: null, retry: "now" });
    expect(afterClose(CLOSE.starting)).toEqual({ phase: "waiting", retry: "starting" });
    expect(afterClose(CLOSE.lagging)).toEqual({ phase: "lagging", retry: "later" });
    expect(afterClose(CLOSE.restart)).toEqual({ phase: "restarting", retry: "later" });
    expect(afterClose(1006)).toEqual({ phase: "reconnecting", retry: "later" });
    const refusals: [number, TerminalPhase][] = [
      [CLOSE.signedOut, "signedOut"],
      [CLOSE.notFound, "notFound"],
      [CLOSE.noTerminal, "noTerminal"],
      [CLOSE.gone, "gone"],
      [CLOSE.exited, "exited"],
      [CLOSE.busy, "busy"],
      [CLOSE.unreachable, "unreachable"],
      [CLOSE.error, "error"],
      [CLOSE.tooBig, "error"],
      [4499, "error"], // an app code this build doesn't know never loops
    ];
    for (const [code, phase] of refusals) expect(afterClose(code), String(code)).toEqual({ phase, retry: "no" });
  });

  it("gives every state but watching a plain message and a next step, even with nothing optional on offer", () => {
    for (const [phase, copy] of Object.entries(PHASE_COPY) as [TerminalPhase, (typeof PHASE_COPY)[TerminalPhase]][]) {
      if (phase === "watching") {
        expect(copy).toMatchObject({ word: "Watching · view-only", text: null });
        continue;
      }
      expect(copy.text, phase).toMatch(/\.$|…$/);
      expect(nextSteps(phase, new Set()).length, phase).toBeGreaterThan(0);
    }
    expect(nextSteps("gone", new Set(["results", "rerun"]))).toEqual(["results", "rerun"]);
    expect(nextSteps("gone", new Set())).toEqual(["close"]);
    expect(PHASE_COPY.waiting.text).toContain("Worker starting…");
  });

  it("builds the SSH command from the Sandbox id, and from nothing that isn't one", () => {
    expect(sshCommand("pf-run-run-08-0a1b2c3d4e")).toBe("databricks sandbox ssh pf-run-run-08-0a1b2c3d4e");
    expect(sshCommandOf(withSandboxId("pf-box-1a2b3c4d5e"))).toBe("databricks sandbox ssh pf-box-1a2b3c4d5e");
    // No live Sandbox (`sandbox_id` null), or no terminal at all: nothing, never the pf-run-* name
    expect(sshCommandOf(withSandboxId(null))).toBeNull();
    expect(sshCommandOf(fakeRunView({ terminal: null }))).toBeNull();
    for (const bad of [null, "", "pf-run-08; rm -rf ~", "PF-RUN", "-pf", "pf-", `p${"a".repeat(63)}`]) {
      expect(sshCommand(bad), String(bad)).toBeNull();
    }
  });
});
