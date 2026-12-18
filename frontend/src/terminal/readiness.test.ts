import { describe, expect, it } from "vitest";
import { derivePhase, readinessLabel, statusPollMs } from "./readiness";

describe("terminal readiness vocabulary (#126 / #128)", () => {
  it("passes the server's phase through, including the new truthful states", () => {
    for (const phase of ["awaiting_session", "paused_auth", "disabled", "ready"] as const) {
      expect(derivePhase({ phase, installed: true, configured: true }, false)).toBe(phase);
    }
    expect(derivePhase({ phase: "ready", installed: true, configured: true }, true)).toBe(
      "provisioning"
    );
    expect(derivePhase(null, false)).toBe("idle");
  });

  it("labels each phase with one literal claim", () => {
    expect(readinessLabel("ready", "system.ai")).toBe("Ready · system.ai");
    expect(readinessLabel("awaiting_session")).toBe("Waiting for your session");
    expect(readinessLabel("paused_auth")).toBe("Paused · Sign in again");
    expect(readinessLabel("disabled")).toBe("Terminal off");
    expect(readinessLabel("error")).toBe("Setup needs attention");
    expect(readinessLabel("idle")).toBe("Coding agents not set up");
    expect(readinessLabel("provisioning")).toBe("Setting up coding agents…");
    expect(readinessLabel("awaiting_bearer")).toBe("Setting up coding agents…");
  });

  it("re-polls every 60 s while ready or paused, 15 s while waiting, never when off", () => {
    expect(statusPollMs("provisioning", null)).toBe(3000);
    expect(statusPollMs("ready", "enabling")).toBe(3000);
    expect(statusPollMs("awaiting_bearer", null)).toBe(15000);
    expect(statusPollMs("awaiting_session", null)).toBe(15000);
    expect(statusPollMs("ready", null)).toBe(60000);
    expect(statusPollMs("paused_auth", "paused_auth")).toBe(60000);
    expect(statusPollMs("idle", "active")).toBe(60000);
    expect(statusPollMs("idle", null)).toBe(0);
    expect(statusPollMs("error", null)).toBe(0);
    expect(statusPollMs("disabled", null)).toBe(0);
  });
});
