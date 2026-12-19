import { describe, expect, it, vi } from "vitest";
import { fetchInstallStatus, installRows } from "./installStatus";

// #163, design spec §7.3 and §11: the three install rows show exactly what /api/setup/status
// reported, in fixed copy, and leave out anything it did not report or sent in an unknown shape.

const BANDS = { block_threshold: 0.9, flag_threshold: 0.8 };

function reply(body: unknown, ok = true) {
  return vi.fn(async () => ({ ok, json: async () => body }) as Response);
}

async function rowsFor(body: unknown) {
  return installRows(await fetchInstallStatus(reply(body)));
}

describe("install readout rows", () => {
  it.each([
    [{ state: "reachable", checked_at: 1, error: null }, "Reachable"],
    [{ state: "unreachable", checked_at: 1, error: "PermissionDenied" }, "Not reachable (PermissionDenied)"],
    [{ state: "unreachable", checked_at: 1, error: "TimeoutError" }, "Not reachable (timed out)"],
    [{ state: "needs_sign_in", checked_at: null, error: null }, "Checked after the secure-code sign-in"],
  ])("Sandboxes %j", async (sandboxes, text) => {
    expect(await rowsFor({ sandboxes })).toEqual([["Sandboxes", text]]);
  });

  it("names the judge's warehouse, or says the Sandbox finds one, with the score bands", async () => {
    expect(await rowsFor({ injection_judge: { warehouse_id: "abc123", ...BANDS } })).toEqual([
      ["Injection judge", "Configured warehouse abc123 · blocks ≥ 0.9, flags 0.8–0.9"],
    ]);
    expect(await rowsFor({ injection_judge: { warehouse_id: null, ...BANDS } })).toEqual([
      ["Injection judge", "Warehouse auto-discovered in the Sandbox · blocks ≥ 0.9, flags 0.8–0.9"],
    ]);
  });

  it("says tracing is unknown when the backend cannot tell", async () => {
    expect(await rowsFor({ unified_tracing: { state: "unknown" } })).toEqual([
      ["Tracing", "Unknown: not checked by this app"],
    ]);
  });

  it("orders the rows as §7.3 does and leaves out what was not reported", async () => {
    const rows = await rowsFor({
      unified_tracing: { state: "unknown" },
      sandboxes: { state: "reachable", checked_at: 1, error: null },
      injection_judge: null,
    });
    expect(rows.map(([name]) => name)).toEqual(["Sandboxes", "Tracing"]);
    // Unknown states or shapes are never shown as something else
    expect(
      await rowsFor({
        sandboxes: { state: "enabled" },
        injection_judge: { warehouse_id: 7, ...BANDS },
        unified_tracing: { state: "on" },
      })
    ).toEqual([]);
  });

  it("shows no rows when the status can't be read", async () => {
    expect(installRows(await fetchInstallStatus(reply({}, false)))).toEqual([]);
    const failing = vi.fn(async () => {
      throw new TypeError("network");
    });
    expect(await fetchInstallStatus(failing)).toBeNull();
  });
});
