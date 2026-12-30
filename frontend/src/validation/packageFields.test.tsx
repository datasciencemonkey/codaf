// @vitest-environment node
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import builder from "../../../backend/codaf/validation/package.py?raw";
import readable from "../../../backend/codaf/validation/readable.py?raw";
import compared from "../../../backend/codaf/validation/compared.py?raw";
import api from "../../../backend/codaf/api/validations.py?raw";
import type { Manifest, ValidationView } from "../api/validations";
import { changedParts, PackageContents } from "./PackageContents";
import { IF_REAL } from "./SeenSecrets";
import { asksToCheck, namesCheck, namesReload, SIGNED_OUT, SUBJECT } from "./waits";
import { SENT } from "./words";

// The server's words for the next step, in the routes or in a module of their own (#513)
const step = import.meta.glob<string>("../../../backend/codaf/validation/next_step.py", { query: "?raw", import: "default", eager: true });
const routes = [api, ...Object.values(step)].join("\n");

// The owner approves the exact contents (#379), so the page is held to what the server's builder
// writes. In node, because only there may a test read a file outside frontend/.

const textOf = (manifest: Manifest) => renderToStaticMarkup(<PackageContents manifest={manifest} facts={[]} />).replace(/<[^>]*>/g, "");

it("knows every way the server begins the words for a pause, or a pause would be told twice", () => {
  const said = [...routes.matchAll(/_trying_again\(\s*"([^"]+)"/g)].map((m) => m[1]);
  expect([...new Set(said)].sort()).toEqual([...new Set(Object.values(SUBJECT))].sort());
  expect(routes).toContain('f"{what} hit a temporary problem.');
  // The whole sentence: other messages of the server ask for a reload too
  expect(/_SIGN_IN_AGAIN = \(\s*"you", "([^"]+)"\s*\)/.exec(routes)?.[1]).toBe(`${SIGNED_OUT} Reload the page to go on.`);
});

it("sees every time the server's words ask for a check or a reload, or its button would be missing", () => {
  // As the server writes them, each one whole
  const words = [...routes.replace(/"\s*\n\s*f?"/g, "").matchAll(/"([^"\n]{12,})"/g)].map((m) => m[1]);
  const at = (code: string, text: string) => ({ next_step: { code, who: "you", text, item_id: null } }) as unknown as ValidationView;
  // The sentences of the review step begin with a space
  const added = words.filter((text) => text.startsWith(" "));
  const [checks, reloads] = [added.filter((t) => namesCheck(at("review_package", t))), added.filter((t) => namesReload(at("review_package", t)))];
  expect(checks).toEqual([" Some of your evidence was not compared. You can check again, or go on.", " Your words changed after the comparison. You can check again, or go on."]);
  expect(reloads).toEqual([" Some of your evidence waits for a new sign-in. Reload the page, or go on."]);
  // A step of its own, and it has the button in it
  expect(words.filter((text) => /\bcheck again\b/i.test(text) && !text.startsWith(" ") && /^(A check needs|Your file could)/.test(text))).toHaveLength(2);
  expect(asksToCheck(at("check_again", ""))).toBe(true);
});

describe("what the package shows", () => {
  // A manifest with a value of its own in every field the server's builder writes, by its name there
  const FIELDS: Readonly<Record<string, string>> = {
    format: "format-x@9", app_version: "9.8.7", validation_id: "vid-1", cycle_id: "cid-1", cycle_number: "Number 42", origin: "First check",
    partner_name: "Partner X", product_name: "Product X", track: "MCP server", checklist: "mcpm@7", id: "item.id.x", sha256: "sha-of-file", score: "score 77",
    commit_sha: "c0ffee", expectations: "Expect X", points: "Point X", title: "Item X", detail: "Detail X", source: "Agent-written text", file_id: "fid-1",
    start_s: "1:01", end_s: "1:09", facts: "fact.id.x", value: "No", reason: "Reason X", items: "Item X", must_pass: "Must have", status: "Partly shown",
    evidence: "Your demo", observation: "speaks against this", moments: "1:01 to 1:09", claims: "Claim X", item_id: "item.id.x", words: "Claim X", files: "file-x.mp4",
    name: "file-x.mp4", kind: "Demo", size_bytes: "7.7 MB", entry: "files/fid-1-file-x.mp4", withdrawn_files: "gone-x.png", contradicted: "It spoke against: Item X",
    not_compared: "What was not compared", why: "Why X", item_ids: "Item X",
    earlier_contradictions: "What spoke against an item before", check: "in check 41",
    edited: "You changed the words here", read_as: "Read X", left_out_points: "You left these out", clip_withdrawn: "in a clip that you withdrew", answered: "You withdrew the clip before you answered these", points_not_answered: "Seen by the app. The partner did not say anything about it.", unanswered: "You did not answer: fact.open.x",
    questions_copied_by_partner: "Questions you copied in", from_check: ", from check 40", found_before_rewording: ", found before the description was changed", after_check: "Copied in after check 41", answer: "Reply X",
    pages: "page-x.html", layout: "Layout 71",
    partner_says_not_real: "you said that it is not a real one", page: "on or near page 7", kinds: "a Databricks token and a GitHub token",
  };
  const file = { file_id: "fid-1", kind: "demo" as const, name: "file-x.mp4", size_bytes: 7_700_000, sha256: "sha-of-file" };
  const manifest = {
    format_version: "format-x@9", app_version: "9.8.7", validation_id: "vid-1", cycle_id: "cid-1", cycle_number: 42, origin: "first" as const, partner_name: "Partner X",
    product_name: "Product X", track: "mcpm" as const, checklist: "mcpm@7", checklist_sha256: "sha-of-list", score: 77, commit_sha: "c0ffee", expectations: "Expect X",
    points: [{ title: "Point X", detail: "Detail X", source: "demo" as const, edited: false, read_as: null, file_id: "fid-1", clip_withdrawn: false, start_s: 61 },
      { title: "Mine X", detail: null, source: "demo" as const, edited: true, read_as: "Read X", file_id: "fid-1", clip_withdrawn: false, start_s: 62 }],
    points_not_answered: [{ read_as: "Silent X", file_id: "fid-1", start_s: 64 }],
    left_out_points: [
      { title: null, read_as: "Left X", answered: true, file_id: "fid-1", clip_withdrawn: false, start_s: 63 },
      { title: null, read_as: "Asked X", answered: false, file_id: null, clip_withdrawn: true, start_s: 65 }], facts: [{ fact_id: "fact.id.x", value: false, reason: "Reason X" }],
    items: [{ item_id: "item.id.x", title: "Item X", must_pass: true, status: "partly" as const, claim: "Claim X", claim_from_check: 39, unanswered: ["fact.open.x"],
      evidence: [{ source: "demo" as const, answer: "contradicts" as const, file_id: "fid-1", from_check: 40, found_before_rewording: true, moments: [{ start_s: 61, end_s: 69 }] }] }],
    not_real: [{ file_id: "fid-1", start_s: 66, page: null, kinds: ["databricks_pat", "github_token"] }, { file_id: "fid-1", start_s: null, page: 7, kinds: ["not_known_here"] }],
    questions: [{ after_check: 41, item_id: "item.id.x", title: "Item X", words: "Ask X", answer: "Reply X" }],
    files: [{ ...file, contradicted: null, entry: "files/fid-1-file-x.mp4" }], removed_files: [{ ...file, file_id: "fid-2", kind: "diagram" as const, name: "gone-x.png", entry: null, contradicted: ["item.id.x"] }],
    pages: { layout: 71, files: [{ entry: "page-x.html", sha256: "sha-of-page" }] },
    not_compared: [{ source: "demo" as const, file_id: "fid-1", why: "Why X", item_ids: ["item.id.x"] }],
    earlier_contradictions: [
      { check_number: 41, source: "demo" as const, file_id: "fid-3", name: "before-x.mp4", sha256: "sha-before", commit_sha: null, why: "Why before.", items: [{ item_id: "item.id.x", title: "Item before", must_pass: true, moments: [{ start_s: 75, end_s: null }] }] },
      { check_number: 40, source: "repo" as const, file_id: null, name: null, sha256: null, commit_sha: "beefbeef", why: "Why code.", items: [{ item_id: "gone.id.x", title: null, must_pass: null, moments: [] }] },
    ],
  };

  it("has every field the server's builder writes, so a new one there fails here", () => {
    const body = (name: string) => new RegExp(`\\ndef ${name}\\([\\s\\S]*?(?=\\n(?:def |async def |class |# ---))`).exec({ by_evidence: compared, listed: readable, _hashes: readable }[name] ?? builder)![0];
    const keys = [...["build_manifest", "_withdrawn", "_item_of", "_earlier_contradictions", "moment_times", "by_evidence", "listed", "_hashes"].map(body).join("\n").matchAll(/"(\w+)": |manifest\["(\w+)"\] = /g)].map((m) => m[1] ?? m[2]);
    const evidence = [...body("_evidence").matchAll(/entry(?:\["(\w+)"\]| = \{([^}]*)\})/g)].flatMap((m) => (m[1] ? [m[1]] : [...m[2].matchAll(/"(\w+)":/g)].map((k) => k[1])));
    expect([...new Set([...keys, ...evidence])].sort()).toEqual(Object.keys(FIELDS).sort());
    const shown = textOf(manifest);
    for (const [field, text] of Object.entries(FIELDS)) expect(shown, field).toContain(text);
  });

  it("names only the description when its change marks answers of the same evidence (#514)", () => {
    const old = { ...manifest, expectations: "Expect Y", items: manifest.items.map((i) => ({ ...i, evidence: i.evidence.map((e) => ({ ...e, found_before_rewording: null })) })) };
    expect(changedParts(old, manifest)).toEqual(["description"]);
    // With the same description it is a change of its own, as the server says: the answers were compared again
    expect(changedParts({ ...old, expectations: manifest.expectations }, manifest)).toEqual(["items"]);
    expect(textOf(old)).not.toContain("before the description was changed");
  });

  it("names the file of every point and piece of evidence, and says when it is not in the package", () => {
    const at = (file_id: string | null, start_s: number | null) =>
      textOf({ ...manifest, points: [{ ...manifest.points[0], file_id, start_s }], items: [{ ...manifest.items[0], evidence: [{ source: "document", answer: "supports", file_id, from_check: null, found_before_rewording: null, moments: [] }] }] });
    expect(at("fid-1", null)).toContain("In file-x.mp4");
    expect(at("fid-1", null)).not.toContain("Not in a demo");
    expect(at("fid-2", 61)).toContain("At 1:01 in gone-x.png, which you withdrew");
    expect(at("fid-9", null)).toContain("In a file that is not in this package");
    expect(at("fid-9", 61)).toContain("Your document shows this (a file that is not in this package).");
    expect(at(null, null)).toContain("Not in a demo");
    expect(at(null, null)).toContain("Your document shows this.");
  });

  it("says at an item which questions about it were not answered, in their words (#455)", () => {
    const of = (unanswered: string[] | null) => {
      const items = [{ ...manifest.items[0], unanswered }];
      const facts = [{ fact_id: "fact.open.x", question: "Do people sign in?", value: null, reason: null, answered_at: null }];
      return renderToStaticMarkup(<PackageContents manifest={{ ...manifest, items }} facts={facts} />).replace(/<[^>]*>/g, "");
    };
    expect(of(["fact.open.x"])).toContain("Partly shownYou did not answer: Do people sign in?");
    expect(of(["fact.open.x"])).toContain("Do people sign in?fact.open.x"); // the id, under the technical details
    for (const none of [null, []]) expect(of(none)).not.toMatch(/You did not answer|fact\.open/);
  });

  it("shows each point as what it is: the reader's, reworded with both texts, or left out with its time (#442)", () => {
    const shown = textOf(manifest);
    expect(shown).toContain("2 points, 1 reworded, 1 left out, 2 not answered");
    expect(shown).toContain("Points that you did not answer. The package says: Seen by the app. The partner did not say anything about it.Silent XAt 1:04 in file-x.mp4Agent-written text");
    expect(changedParts({ ...manifest, points_not_answered: [] }, manifest)).toEqual(["points"]);
    expect(shown).toMatch(/before you answered these.*Asked XAt 1:05 in a clip that you withdrewAgent-written text/);
    expect(shown).toContain("Point XDetail XAt 1:01 in file-x.mp4Agent-written text");
    expect(shown).toContain("Mine XAt 1:02 in file-x.mp4Your wordsRead XAgent-written text");
    expect(shown).toContain("Left XAt 1:03 in file-x.mp4Agent-written text");
    expect(changedParts({ ...manifest, left_out_points: [] }, manifest)).toEqual(["points"]);
    // Answered before the app kept its own text, or a package from before: never guessed
    const old = textOf({ ...manifest, points: [{ ...manifest.points[0], edited: null }], left_out_points: [{ title: "Gone X", read_as: null, answered: null, file_id: null, clip_withdrawn: true, start_s: 64 }] });
    expect(old).toContain("we cannot say if you changed the words.Point XDetail XAt 1:01 in file-x.mp4Written by the agent or by you");
    expect(old).toContain("the words can be ours or yours.Gone XAt 1:04 in a clip that you withdrewWritten by the agent or by you");
    expect(old).toContain("We did not keep which.");
    expect(textOf({ ...manifest, points: [{ ...manifest.points[0], file_id: null, clip_withdrawn: true }] })).toContain("Point XDetail XAt 1:01 in a clip that you withdrew");
    const plain = textOf({ ...manifest, points: [manifest.points[0], { ...manifest.points[0], title: "Added X", source: "partner", edited: null }], left_out_points: null });
    expect(plain).not.toMatch(/You left these|changed the words|reworded/);
    expect(plain).toMatch(/Added X.*Your words/);
  });

  it("says what was not compared, by file name and item title, before anything else it shows of the evidence", () => {
    const of = (not_compared: Manifest["not_compared"]) => textOf({ ...manifest, not_compared });
    expect(of(manifest.not_compared)).toContain("file-x.mp4. Why XItem X");
    expect(of([{ source: "repo", file_id: null, why: "Why Y", item_ids: ["item.id.x"] }])).toContain("Your code. Why YItem X");
    expect(of(manifest.not_compared).indexOf("What was not compared")).toBeLessThan(of(manifest.not_compared).indexOf("What your demo shows"));
    const items = Array.from({ length: 40 }, (_, i) => ({ ...manifest.items[0], item_id: `i${i}`, title: `Item ${i}` }));
    const all = { source: "log" as const, file_id: null, why: "Why Z", item_ids: items.map((i) => i.item_id) };
    expect(textOf({ ...manifest, items, not_compared: [all] })).toMatch(/Why Z40 itemsItem 0Item 1/);
    // A newer package that differs only in this says so
    expect(changedParts({ ...manifest, not_compared: [] } as Manifest, manifest as Manifest)).toEqual(["uncompared"]);
    // Older packages do not have it, and nothing is claimed for them
    for (const none of [null, []]) expect(of(none)).not.toContain("not compared");
  });

  it("lists what spoke against an item before, with its check, its times and why it no longer counts", () => {
    const shown = textOf(manifest);
    expect(shown).toContain("before-x.mp4 (not in this package), in check 41. Why before.Item before (must have), at 1:15");
    expect(shown).toContain("Your code, in check 40. Why code.An item that is no longer on the checklist");
    for (const technical of ["fid-3", "sha-before", "beefbeef", "gone.id.x"]) expect(shown).toContain(technical);
    const of = (earlier_contradictions: Manifest["earlier_contradictions"]) => textOf({ ...manifest, earlier_contradictions });
    expect(of([{ ...manifest.earlier_contradictions[0], file_id: "fid-1" }])).toContain("before-x.mp4, in check 41.");
    for (const none of [null, []]) expect(of(none)).not.toContain("spoke against an item before");
    expect(changedParts({ ...manifest, earlier_contradictions: [] }, manifest)).toEqual(["earlier"]);
  });

  it("shows no id of an item that is not on the checklist, and leaves none out", () => {
    const gone = (ids: string[]) => textOf({ ...manifest, not_compared: [{ ...manifest.not_compared[0], item_ids: ids }], removed_files: [{ ...manifest.removed_files[0], contradicted: ids }] });
    const one = gone(["item.id.x", "old.id.1"]);
    expect(one).toContain("Why XItem Xan item that is no longer on the checklist");
    expect(one).toContain("It spoke against: Item X, an item that is no longer on the checklist");
    expect(gone(["old.id.1", "old.id.2"])).toContain("Why X2 items that are no longer on the checklist");
    expect(one).not.toContain("old.id");
  });

  it("never says why a check is repeated", () => {
    const shown = textOf({ ...manifest, origin: "repeated" });
    expect(shown).toContain("Repeated check");
    expect(shown).not.toMatch(/renew|resubmit|year/i);
  });
});

it("says of a token in a file what the server says when it refuses, in the same order (#510)", () => {
  const said = /IF_REAL: Final = \(([\s\S]*?)\n\)/.exec(builder)![1].replace(/"\s*\n\s*"/g, "").trim();
  expect(said).toBe(`"${IF_REAL}"`);
  expect(IF_REAL).toMatch(/make it invalid first.*Then hide it, upload the file again and remove the old one/);
});

it("says after a send what the server says (#438)", () => {
  expect(routes.replace(/"\n\s*"/g, "")).toContain(`"${SENT}"`);
});
