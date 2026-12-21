// @vitest-environment node
import openapiTS, { astToString, COMMENT_HEADER } from "openapi-typescript";
import { describe, expect, it } from "vitest";
import spec from "../../../shared/openapi.json";
import committed from "./schema.ts?raw";

// Floorplan spec §7.1: `schema.ts` is generated from the backend's contract and committed. A
// contract change that lands without `npm run api:gen` fails here.
describe("src/api/schema.ts", () => {
  it("is what openapi-typescript generates from shared/openapi.json", async () => {
    const fresh = COMMENT_HEADER + astToString(await openapiTS(spec as never, { silent: true }));
    expect(committed === fresh, "stale: run `npm run api:gen` in frontend/").toBe(true);
  });
});
