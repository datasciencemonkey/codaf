// @vitest-environment node
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import builder from "../../../backend/codaf/validation/package.py?raw";
import type { Manifest } from "../api/validations";
import { PackageContents } from "./PackageContents";

// The owner approves the exact contents (#379), so the page is held to what the server's builder
// writes. In node, because only there may a test read a file outside frontend/.

const textOf = (manifest: Manifest) => renderToStaticMarkup(<PackageContents manifest={manifest} facts={[]} />).replace(/<[^>]*>/g, "");

describe("what the package shows", () => {
  // A manifest with a value of its own in every field the server's builder writes, by its name there
  const FIELDS: Readonly<Record<string, string>> = {
    format: "format-x@9", app_version: "9.8.7", validation_id: "vid-1", cycle_id: "cid-1", cycle_number: "Number 42", origin: "First check",
    partner_name: "Partner X", product_name: "Product X", track: "MCP server", checklist: "mcpm@7", id: "item.id.x", sha256: "sha-of-file", score: "score 77",
    commit_sha: "c0ffee", expectations: "Expect X", points: "Point X", title: "Item X", detail: "Detail X", source: "Agent-written text", file_id: "fid-1",
    start_s: "1:01", end_s: "1:09", facts: "fact.id.x", value: "No", reason: "Reason X", items: "Item X", must_pass: "Must have", status: "Partly shown",
    evidence: "Your demo", observation: "speaks against this", moments: "1:01 to 1:09", claims: "Claim X", item_id: "item.id.x", words: "Claim X", files: "file-x.mp4",
    name: "file-x.mp4", kind: "Demo", size_bytes: "7.7 MB", entry: "files/fid-1-file-x.mp4", withdrawn_files: "gone-x.png", contradicted: "It spoke against: Item X",
  };
  const file = { file_id: "fid-1", kind: "demo" as const, name: "file-x.mp4", size_bytes: 7_700_000, sha256: "sha-of-file" };
  const manifest = {
    format_version: "format-x@9", app_version: "9.8.7", validation_id: "vid-1", cycle_id: "cid-1", cycle_number: 42, origin: "first" as const, partner_name: "Partner X",
    product_name: "Product X", track: "mcpm" as const, checklist: "mcpm@7", checklist_sha256: "sha-of-list", score: 77, commit_sha: "c0ffee", expectations: "Expect X",
    points: [{ title: "Point X", detail: "Detail X", source: "demo" as const, file_id: "fid-1", start_s: 61 }], facts: [{ fact_id: "fact.id.x", value: false, reason: "Reason X" }],
    items: [{ item_id: "item.id.x", title: "Item X", must_pass: true, status: "partly" as const, claim: "Claim X",
      evidence: [{ source: "demo" as const, answer: "contradicts" as const, file_id: "fid-1", moments: [{ start_s: 61, end_s: 69 }] }] }],
    files: [{ ...file, contradicted: null, entry: "files/fid-1-file-x.mp4" }], removed_files: [{ ...file, file_id: "fid-2", kind: "diagram" as const, name: "gone-x.png", entry: null, contradicted: ["item.id.x"] }],
  };

  it("has every field the server's builder writes, so a new one there fails here", () => {
    const body = (name: string) => new RegExp(`\\ndef ${name}\\([\\s\\S]*?(?=\\n(?:def |async def |class |# ---))`).exec(builder)![0];
    const keys = [...["build_manifest", "_withdrawn", "moment_times"].map(body).join("\n").matchAll(/"(\w+)": /g)].map((m) => m[1]);
    const evidence = [...body("_evidence").matchAll(/entry(?:\["(\w+)"\]| = \{([^}]*)\})/g)].flatMap((m) => (m[1] ? [m[1]] : [...m[2].matchAll(/"(\w+)":/g)].map((k) => k[1])));
    // The server's part lands first (#377). The next screens PR shows this field and removes the exception
    const next = new Set(["not_compared"]);
    expect([...new Set([...keys, ...evidence])].filter((k) => !next.has(k)).sort()).toEqual(Object.keys(FIELDS).sort());
    const shown = textOf(manifest);
    for (const [field, text] of Object.entries(FIELDS)) expect(shown, field).toContain(text);
  });

  it("names the file of every point and piece of evidence, and says when it is not in the package", () => {
    const at = (file_id: string | null, start_s: number | null) =>
      textOf({ ...manifest, points: [{ ...manifest.points[0], file_id, start_s }], items: [{ ...manifest.items[0], evidence: [{ source: "document", answer: "supports", file_id, moments: [] }] }] });
    expect(at("fid-1", null)).toContain("In file-x.mp4");
    expect(at("fid-1", null)).not.toContain("Not in a demo");
    expect(at("fid-2", 61)).toContain("At 1:01 in gone-x.png, which you withdrew");
    expect(at("fid-9", null)).toContain("In a file that is not in this package");
    expect(at("fid-9", 61)).toContain("Your document shows this (a file that is not in this package).");
    expect(at(null, null)).toContain("Not in a demo");
    expect(at(null, null)).toContain("Your document shows this.");
  });

  it("never says why a check is repeated", () => {
    const shown = textOf({ ...manifest, origin: "repeated" });
    expect(shown).toContain("Repeated check");
    expect(shown).not.toMatch(/renew|resubmit|year/i);
  });
});
