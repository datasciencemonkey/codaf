import { describe, expect, it } from "vitest";
import { fakeRunView } from "../api/fake/runView.fake";
import { CLOSE } from "../api/runTerminal";
import type { RunView } from "../api/types";
import type { TerminalControl } from "../api/runTerminal";
import { afterClose, controlSaid, nextSteps, PHASE_COPY, sshCommand, sshCommandOf, type TerminalPhase } from "./terminalModel";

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

  it("says once, in plain words, why control ended or was refused, and what a held send or Ctrl-C did", () => {
    const view: TerminalControl = {
      socketId: "sock",
      mode: "view",
      canTakeControl: true,
      blockedReason: null,
      writer: null,
      idleDropSeconds: null,
      sharedSandbox: false,
      turn: "unknown",
      heldBytes: 0,
      heldPreview: null,
      pendingConfirm: null,
      reason: "opened",
      message: null,
    };
    const control: TerminalControl = { ...view, mode: "control", writer: "this", reason: "granted" };
    const said = (was: TerminalControl | null, now: Partial<TerminalControl>) => controlSaid(was, { ...(was ?? view), ...now });
    const dropped = (reason: TerminalControl["reason"], message: string | null = null) => said(control, { mode: "view", writer: null, reason, message });

    // Losing control: the relay's own words when it has them, else ours; never silent
    expect(dropped("idle", "Nothing was typed for a while, so control went back to view.")).toEqual({
      tone: "warn",
      text: "Nothing was typed for a while, so control went back to view.",
    });
    expect(dropped("shared_sandbox")?.text).toBe("Another run joined this Sandbox, so control went back to view. Sign in with secure code to take control.");
    expect(dropped(null)?.text).toBe("Control ended, so you're watching view-only again.");
    expect(dropped("handed_back")).toEqual({ tone: "info", text: "You handed back control. Watching, view-only." });
    expect(dropped("handed_back", "6 held bytes were dropped.")?.text).toBe("You handed back control. 6 held bytes were dropped.");
    // A refusal, input that didn't arrive, a held send, a Ctrl-C sent or not confirmed in time
    expect(said(view, { reason: "refused", message: "That Take control ticket was used." })).toEqual({ tone: "warn", text: "That Take control ticket was used." });
    expect(said(control, { reason: "not_sent", message: null })?.tone).toBe("warn");
    expect(said(control, { reason: "held_sent", message: null })?.text).toBe("Sent what you typed while the worker was mid-turn.");
    expect(said(control, { reason: "interrupt_sent" })?.text).toBe("Sent Ctrl-C to the worker.");
    expect(said(control, { reason: "interrupt_cancelled", message: "Ctrl-C wasn't confirmed in time, so it wasn't sent." })?.tone).toBe("info");
    // Held input that is full: what was typed didn't fit, so it is said, never "will send"
    const holding: TerminalControl = { ...control, reason: "held", heldBytes: 65536, heldPreview: "x" };
    expect(controlSaid(holding, { ...holding, message: "Held input is full (64 KiB). Wait for the turn to end, or discard it." })).toEqual({
      tone: "warn",
      text: "Held input is full (64 KiB). Wait for the turn to end, or discard it.",
    });
    // Nothing to say: the banner, the held line, the confirm and the button say these themselves
    for (const reason of ["granted", "turn", "held", "confirm_interrupt", "unguarded_command", "shared_sandbox"] as const) {
      expect(said(control, { reason }), reason).toBeNull();
    }
    expect(said(control, { reason: "interrupt_cancelled", message: null })).toBeNull();
    expect(said(view, { reason: "taken_elsewhere", writer: "other", canTakeControl: false })).toBeNull();
    expect(controlSaid(null, view)).toBeNull();
  });
});
