// Generates src/api/schema.ts from shared/openapi.json (#198, #201): `npm run api:gen`.
// The header records the contract's sha256, so schema.test.ts knows which contract it came from:
// strict while they match, and tolerant of a later additive regeneration a be- PR may land (#204).
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import openapiTS, { astToString, COMMENT_HEADER } from "openapi-typescript";

const source = new URL("../../shared/openapi.json", import.meta.url);
const target = new URL("../src/api/schema.ts", import.meta.url);
const raw = readFileSync(source, "utf8");
const sha = createHash("sha256").update(raw).digest("hex");
const body = astToString(await openapiTS(JSON.parse(raw), { silent: true }));
writeFileSync(target, `${COMMENT_HEADER}// shared/openapi.json sha256:${sha}\n\n${body}`);
console.log(`src/api/schema.ts <- shared/openapi.json (sha256 ${sha.slice(0, 12)})`);
