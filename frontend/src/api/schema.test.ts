// @vitest-environment node
import openapiTS, { astToString, COMMENT_HEADER } from "openapi-typescript";
import { describe, expect, it } from "vitest";
import contractText from "../../../shared/openapi.json?raw";
import committed from "./schema.ts?raw";
import viewsSource from "./views.ts?raw";

// Floorplan spec §7.1: `schema.ts` is generated from the backend's contract (`npm run api:gen`)
// and committed, with the sha256 of the contract it came from in its header.
// - Same contract: the file must be exactly what the generator writes (no hand edits, not stale).
// - The contract moved on: only an additive change can have landed without an fe- PR (a be- PR
//   may regenerate shared/ additively, #204; the CI lane job proves it). The frozen types stay
//   valid, so the views the frontend names must simply all still exist; the next fe- PR
//   regenerates to use what was added.
async function sha256Hex(text: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}

const generatedFrom = /^\/\/ shared\/openapi\.json sha256:([0-9a-f]{64})$/m.exec(committed)?.[1];

describe("src/api/schema.ts", () => {
  it("is generated from shared/openapi.json, or from an earlier contract this one only extends", async () => {
    expect(generatedFrom, "regenerate with `npm run api:gen` in frontend/").toBeTruthy();
    const contractSha = await sha256Hex(contractText);
    const contract = JSON.parse(contractText) as { components: { schemas: Record<string, unknown> } };
    if (generatedFrom === contractSha) {
      const fresh = astToString(await openapiTS(contract as never, { silent: true }));
      const expected = `${COMMENT_HEADER}// shared/openapi.json sha256:${contractSha}\n\n${fresh}`;
      expect(committed === expected, "stale or edited: run `npm run api:gen` in frontend/").toBe(true);
    }
    const named = [...viewsSource.matchAll(/Schemas\["([A-Za-z]+)"\]/g)].map((m) => m[1]);
    expect(named.length).toBeGreaterThan(10);
    expect(named.filter((name) => !(name in contract.components.schemas))).toEqual([]);
  });
});
