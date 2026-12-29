import { describe, expect, it } from "vitest";
import { everyStage, validationView } from "../api/fake/validations.fake";
import { checklistGroups, waysToShow } from "./checklistModel";
import { itemsBehind, mention, questionsFor } from "./questions";
import { uploadProblem } from "./uploads";
import { readUserAgent } from "./userAgent";
import { createStatements, namesOf, namesReady, volumePaths } from "./volumes";
import * as words from "./words";

const at = (id: string) => validationView(everyStage().find((v) => v.id === id)!);

describe("the User-Agent, pasted as the product sends it", () => {
  it.each([
    ["Acme_Sync", "Acme_Sync"],
    ["Acme_Sync/1.2", "Acme_Sync"],
    ["User-Agent: Acme_Sync/1.2", "Acme_Sync"],
    ["PyDatabricksSqlConnector/3.1.0 (Acme_Sync/1.2)", "Acme_Sync"],
    ["databricks-sdk-py/0.40 python/3.11 os/linux upstream/Acme_Sync upstream-version/1.2", "Acme_Sync"],
  ])("%s names %s", (pasted, product) => expect(readUserAgent(pasted)).toEqual({ product }));

  it("says what is wrong, and says nothing about an empty field", () => {
    expect(readUserAgent("  ")).toBeNull();
    expect(readUserAgent("python-requests/2.32")).toMatchObject({ problem: expect.stringContaining("Every product on this driver") });
    expect(readUserAgent("AcmeSync/1.2")).toMatchObject({ problem: expect.stringContaining("underscore") });
    expect(readUserAgent("Acme_Sync/1.2 Acme_Load/2.0")).toMatchObject({ problem: expect.stringContaining("more than one") });
  });
});

describe("the checklist, a few at a time", () => {
  it("puts what speaks against the partner first, then what to show, and folds the rest", () => {
    const view = at("fix");
    const groups = checklistGroups(view.items);
    expect(groups.map((g) => [g.id, g.first > 0])).toEqual([["fix", true], ["todo", true], ["found", false], ["databricks", false]]);
    // Every item is in exactly one group
    expect(groups.flatMap((g) => g.items).length).toBe(view.items.length);
    expect(Math.max(...groups.map((g) => g.first))).toBe(3);
  });

  it("holds nothing against an item while its question has no answer (#455)", () => {
    const { items } = at("fix");
    const [bad] = checklistGroups(items)[0].items;
    const groups = checklistGroups(items, { unanswered: bad.applies_when });
    expect(groups[0]).toMatchObject({ id: "ask", items: [{ item_id: bad.item_id }] });
    expect(groups.some((g) => g.id === "fix")).toBe(false);
    expect(groups.flatMap((g) => g.items).length).toBe(items.length);
  });

  it("promises points for the partner's word only at items that count", () => {
    const { items } = at("prove");
    const said = items.map((i) => ({ ...i, status: "claimed" as const, by_word: true }));
    const [told, confirmed] = checklistGroups(said);
    expect([told.id, confirmed.id]).toEqual(["told", "confirmed"]);
    expect(told.items.some((i) => i.who === "partner_confirms")).toBe(false);
    expect(confirmed.items.map((i) => i.item_id)).toContain("connected.uc.acceptable_use");
    expect(confirmed.note).not.toMatch(/points/);
  });

  it("puts items that may not apply later", () => {
    const view = at("prove");
    const { ask } = questionsFor(view);
    const todo = checklistGroups(view.items, { doubtful: ask.map((f) => f.fact_id) }).find((g) => g.id === "todo")!.items;
    const doubtful = todo.map((i) => i.applies_when.some((f) => ask.some((q) => q.fact_id === f)));
    expect(doubtful.indexOf(true)).toBe(doubtful.lastIndexOf(false) + 1);
  });

  it("offers the easiest way first, and never one that would not count", () => {
    const { items } = at("prove");
    const ways = (id: string) => waysToShow(items.find((i) => i.item_id === id)!);
    expect(ways("connected.docs")).toEqual(["document", "tell"]);
    expect(ways("connected.telemetry.sql")).toEqual(["log", "repo", "tell"]);
    expect(ways("connected.uc.acceptable_use")).toEqual(["tell"]);
    expect(ways("connected.review")).toEqual([]);
    expect(ways("connected.demo")).toEqual([]);
  });
});

describe("which questions are asked", () => {
  it("asks only what could shorten the list, most first, and takes what was shown as a yes", () => {
    const view = validationView({ ...everyStage().find((v) => v.id === "prove")!, facts: {} });
    const { ask, mentioned } = questionsFor(view);
    const counts = ask.map((f) => itemsBehind(f.fact_id, view.items).length);
    expect(counts).toEqual([...counts].sort((a, b) => b - a));
    expect(counts.every((n) => n > 0)).toBe(true);
    expect(ask.length + mentioned.length).toBeLessThanOrEqual(view.facts.length);
    expect(mentioned.find((m) => m.fact.fact_id === "uses_sql")).toMatchObject({ word: "Runs a SQL query", at: 44 });
    expect(ask.map((f) => f.fact_id)).toContain("uses_lakebase");
    expect(ask.map((f) => f.fact_id)).not.toContain("uses_sql");
  });

  it.each([
    ["It connects with JDBC.", true],
    ["Our product does not use JDBC.", false],
    ["It works without a JDBC driver.", false],
    ["It doesn’t need JDBC.", false],
    ["JDBC support is planned.", false],
    ["Admins may use JDBC.", false],
    ["We dropped JDBC last year.", false],
    ["JDBC was removed.", false],
    ["We stopped using JDBC.", false],
    // An abbreviation does not end the sentence that says no
    ["It has no legacy drivers, e.g. JDBC.", false],
    ["It does not need ODBC, etc. or JDBC.", false],
    // One sentence each way is not a yes
    ["It connects with JDBC. The cloud edition never uses JDBC.", false],
    ["It never stores data. It connects with JDBC.", true],
  ])("%s says the product uses JDBC: %s", (said, yes) => {
    const world = everyStage().find((v) => v.id === "prove")!;
    world.expectations = said;
    const { ask, mentioned } = questionsFor(validationView(world));
    expect(mentioned.some((m) => m.fact.fact_id === "uses_jdbc")).toBe(yes);
    expect(ask.some((f) => f.fact_id === "uses_jdbc")).toBe(!yes);
  });

  // A bare word that other things have too is no yes (#532): the sentences on the right were taken as one
  it.each([
    ["is_agent", "Acme is an AI agent that answers questions about sales.", "The log shows the User-Agent Acme_Sync/1.2. A support agent opens the ticket. The Databricks AI assistant helps to write the query."],
    ["is_bi", "People build charts in it: it creates dashboards from tables.", "The dashboard of the app shows the last five runs."],
    ["is_embedded", "Acme runs embedded in another vendor's platform.", "The settings show an embedded help video."],
    ["writes_data", "It loads orders into Unity Catalog every night.", "The page loads, and the person writes a name for the connection. The person saves the connection settings in Databricks."],
    ["stages_files", "It stages the files in a volume first.", "Choose the staging environment. This is stage 2 of the set-up."],
    ["has_connector_list", "The page opens the connector gallery.", "Data source: main.sales.orders"],
    ["runs_python", "It runs the user's own Python in a notebook: it executes Python code.", "The connector is written in Python and uses the Python SDK. The connector runs on Python 3.11."],
    ["is_data_security", "An admin manages row filters in it.", "The person adds a row filter to the grid. Acme respects row-level security in Unity Catalog."],
    ["is_data_privacy", "It encrypts the chosen columns.", "The connection uses TLS encryption, and the model has a tokenizer."],
    ["is_transform", "It transforms the tables.", "It cleans up temporary files."],
    ["uses_api", "It starts jobs through the Jobs API.", "The person pastes an API key. The person pastes an API secret."],
    ["uses_sql", "It runs SQL on a warehouse.", "The source is SQL Server, in a data warehouse. The source is an Azure SQL database."],
  ])("takes %s as a yes only from words that say it", (factId, says, other) => {
    const view = { ...validationView(everyStage().find((v) => v.id === "prove")!), points: [] };
    expect(mention(factId, { ...view, expectations: says })).not.toBeNull();
    expect(mention(factId, { ...view, expectations: other })).toBeNull();
    const [point] = validationView(everyStage().find((v) => v.id === "prove")!).points;
    const shown = (evidence_text: string) => ({ ...view, expectations: null, points: [{ ...point, title: "A screen", evidence_text }] });
    expect(mention(factId, shown(says))).toMatchObject({ at: point.start_s });
    expect(mention(factId, shown(other))).toBeNull();
  });

  it.each([
    ["is_catalog", "Unity Catalog is a data catalog, and Acme reads from it. The details show the lineage."],
    ["is_observability", "Acme starts the job and monitors the job run until it ends. Data quality matters."],
    ["is_guardrail", "Cost guardrails keep the bill low."],
  ])("asks about %s whatever the words are", (factId, expectations) => {
    const view = { ...validationView(everyStage().find((v) => v.id === "prove")!), points: [], expectations };
    expect(questionsFor(view).ask.map((f) => f.fact_id)).toContain(factId);
  });

  it("takes nothing as a yes from a clip that was removed", () => {
    const world = everyStage().find((v) => v.id === "prove")!;
    expect(mention("uses_sql", { ...validationView(world), expectations: null })).not.toBeNull();
    world.files = world.files.map((f) => (f.kind === "demo" ? { ...f, state: "removed" as const } : f));
    expect(mention("uses_sql", { ...validationView(world), expectations: null })).toBeNull();
  });

  it("asks when a demo point says no, whatever the description says", () => {
    const world = everyStage().find((v) => v.id === "prove")!;
    world.expectations = "It connects with JDBC.";
    world.points[0].title = "The driver list shows JDBC is not selected";
    const { ask, mentioned } = questionsFor(validationView(world));
    expect(mentioned.some((m) => m.fact.fact_id === "uses_jdbc")).toBe(false);
    expect(ask.some((f) => f.fact_id === "uses_jdbc")).toBe(true);
  });

  it("stops asking once a no changes nothing", () => {
    const world = everyStage().find((v) => v.id === "prove")!;
    world.facts.uses_genie = { value: false, reason: "No.", at: "2026-12-27T15:00:00Z" };
    const view = validationView(world);
    const { ask, answered } = questionsFor(view);
    expect(answered.map((f) => f.fact_id)).toContain("uses_genie");
    expect(ask.map((f) => f.fact_id)).not.toContain("uses_genie");
  });
});

it("checks a file against the limits before anything is sent", () => {
  expect(uploadProblem("demo", { name: "Demo.MP4", size: 24_000_000 })).toBeNull();
  expect(uploadProblem("demo", { name: "demo.mp4", size: 61_000_000 })).toMatch(/61 MB. The limit is 24 MB. .*two clips/);
  expect(uploadProblem("demo", { name: "demo.mp4", size: 61_000_000 })).not.toMatch(/as many/); // they share 15 minutes
  expect(uploadProblem("diagram", { name: "plan.svg", size: 10 })).toMatch(/png, jpeg or pdf/);
  expect(uploadProblem("other", { name: "guide.pdf", size: 0 })).toMatch(/empty/);
});

it("writes the statements for exactly the two volumes it then saves", () => {
  const names = { catalog: "main", schema: "partner-apps", uploads: "in", outbox: "out" };
  expect(createStatements(names)).toBe("CREATE VOLUME IF NOT EXISTS `main`.`partner-apps`.`in`;\nCREATE VOLUME IF NOT EXISTS `main`.`partner-apps`.`out`;");
  const paths = volumePaths(names);
  expect(namesOf(paths.private_volume, paths.outbox_volume)).toEqual(names);
  expect(namesReady({ ...names, outbox: "IN" })).toBe(false);
  // A name can never close the backticks
  expect(namesReady({ ...names, catalog: "a`; DROP" })).toBe(false);
});

it("reads and writes moments, and never says a verdict", () => {
  expect(["0:06", "1:12", "72", "1:75", "soon"].map(words.secondsOf)).toEqual([6, 72, 72, null, null]);
  expect(words.clock(72.9)).toBe("1:12");
  expect([...Object.values(words.STATUS).map((s) => s.word), ...Object.values(words.WHO), ...Object.values(words.EVIDENCE_SAYS)].join(" ")).not.toMatch(/\bpass|certif|verified/i);
});

it("says what kind of secret a text file had, also for a kind it does not know", () => {
  expect(words.rejectedWords("secret_github_token")).toMatch(/looks like a GitHub token\. Take it out and upload the file again/);
  expect(words.rejectedWords("secret_new_kind")).toMatch(/looks like a password or a token\. Take it out/);
  expect(words.rejectedWords("another")).toMatch(/could not be opened/);
});
