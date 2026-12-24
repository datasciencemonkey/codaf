import { describe, expect, it } from "vitest";
import { fakeRunView } from "../api/fake/runView.fake";
import { CLOSE } from "../api/runTerminal";
import { afterClose, nextSteps, PHASE_COPY, sshCommand, terminalSource, type TerminalPhase } from "./terminalModel";

// Open terminal (design 2026-12-23 "Edge cases", "UX"): which runs have a pane to watch, what
// each close from the relay means, and the words and next step for every state.

const omni = (state: "starting" | "live" | "ended") => ({ state, url: "https://ws.example.com/omnigent/c/s1?o=1", ended_at: null });
const box = (state: "starting" | "running" | "ended" | "deleted", reusable = false) => ({ name: "pf-run-08", state, url: null, deleted_at: null, reusable });

describe("Open terminal's model", () => {
  it("offers a pane only to a run with an Omni worker, and says when it is starting or gone", () => {
    expect(terminalSource(fakeRunView({ omni_session: null }))).toBe("none"); // headless: no TUI
    expect(terminalSource(fakeRunView({ omni_session: omni("live"), sandbox: box("running") }))).toBe("ready");
    expect(terminalSource(fakeRunView({ omni_session: omni("starting"), sandbox: box("running") }))).toBe("waiting");
    expect(terminalSource(fakeRunView({ omni_session: omni("live"), sandbox: box("starting") }))).toBe("waiting");
    expect(terminalSource(fakeRunView({ omni_session: omni("live"), sandbox: box("deleted") }))).toBe("gone");
    expect(terminalSource(fakeRunView({ omni_session: omni("live"), sandbox: box("ended") }))).toBe("gone");
    // The owner's reusable Sandbox outlives the attempt: an open chat goes on in it
    expect(terminalSource(fakeRunView({ omni_session: omni("live"), sandbox: box("ended", true) }))).toBe("ready");
    expect(terminalSource(fakeRunView({ omni_session: omni("ended"), sandbox: box("ended", true) }))).toBe("closed");
  });

  it("reads each close: expiry reconnects at once, a restart or a drop later, a refusal says why", () => {
    expect(afterClose(CLOSE.expired)).toEqual({ phase: null, retry: "now" });
    expect(afterClose(CLOSE.restart)).toEqual({ phase: "restarting", retry: "later" });
    expect(afterClose(1006)).toEqual({ phase: "reconnecting", retry: "later" });
    expect(afterClose(CLOSE.normal)).toEqual({ phase: "lost", retry: "no" });
    expect(afterClose(CLOSE.refused)).toEqual({ phase: "refused", retry: "no" });
    expect(afterClose(CLOSE.sandboxGone)).toEqual({ phase: "gone", retry: "no" });
    expect(afterClose(CLOSE.runClosed)).toEqual({ phase: "closed", retry: "no" });
    expect(afterClose(CLOSE.busy)).toEqual({ phase: "busy", retry: "no" });
    expect(afterClose(CLOSE.unreachable)).toEqual({ phase: "unreachable", retry: "no" });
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
    for (const bad of [null, "", "pf-run-08; rm -rf ~", "PF-RUN", "-pf", "pf-", `p${"a".repeat(63)}`]) {
      expect(sshCommand(bad), String(bad)).toBeNull();
    }
  });
});
