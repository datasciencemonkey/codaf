import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi } from "../api/fake";
import { FloorShell } from "../floor/FloorShell";
import { askMessage } from "./colleague";
import { uploadProblem } from "./uploads";
import { nameText } from "./words";

// A name can hold a character that turns around the text after it (#379): it shows as its code.

const RLO = String.fromCodePoint(0x202e);
const HIDDEN = /[\u200b-\u200f\u202a-\u202e\u2066-\u2069]/;

beforeEach(() => window.localStorage.setItem("pf-view", "validation"));
afterEach(() => window.history.replaceState(null, "", window.location.pathname));

it("shows a hidden character in a product, partner or file name as its code, and changes nothing that is sent", async () => {
  const api = createFakeApi("validations");
  for (const v of api.fake.world.validations.list) {
    v.product = `Acme${RLO}cnyS`;
    v.partner = `Ac${RLO}em`;
    v.files.forEach((f) => (f.name = `demo${RLO}4pm.exe`));
  }
  // Two clips, so that each is named on its button
  const { files } = api.fake.world.validations.list.find((v) => v.id === "type")!;
  files.push({ ...files.find((f) => f.kind === "demo")!, file_id: "second" });
  const open = async (path: string) => {
    cleanup();
    window.history.replaceState(null, "", `#validations${path}`);
    render(
      <ApiProvider api={api}>
        <FloorShell />
      </ApiProvider>
    );
    await screen.findByRole("main", { name: path ? "AcmeU+202EcnyS" : /./ });
  };
  const clean = () => {
    expect(document.body.textContent).not.toMatch(HIDDEN);
    for (const e of document.querySelectorAll("[aria-label]")) expect(e.getAttribute("aria-label")).not.toMatch(HIDDEN);
  };

  await open("");
  expect((await screen.findAllByRole("link", { name: "AcmeU+202EcnyS" })).length).toBeGreaterThan(0);
  clean();
  await open("/points"); // the player
  clean();
  await open("/type"); // the clips and the files
  expect((await screen.findAllByRole("button", { name: /^demoU\+202E4pm\.exe/ })).length).toBe(2);
  clean();
  await open("/review");
  const [part] = await screen.findAllByText("AcmeU+202EcnyS, by AcU+202Eem");
  expect(part.closest(".fp-val-package")!.textContent).toContain("demoU+202E4pm.exe");
  const card = await screen.findByRole("region", { name: "Where AcmeU+202EcnyS stands" });
  expect(within(card).getByText("AcmeU+202EcnyS")).toBeTruthy();
  clean();
  // Only the screen: the server's own package keeps the name as it is
  expect((await api.validations.getPackage("review")).manifest.product_name).toBe(`Acme${RLO}cnyS`);
  const view = await api.validations.get("prove");
  expect(askMessage(view, view.items[0])).not.toMatch(HIDDEN);
});

it("shows it as its code while a file is uploaded, and uploads the file under its own name", async () => {
  const api = createFakeApi("validations");
  const upload = vi.spyOn(api.validations, "upload").mockImplementation(() => new Promise(() => {}));
  window.history.replaceState(null, "", "#validations/upload");
  render(
    <ApiProvider api={api}>
      <FloorShell />
    </ApiProvider>
  );
  await screen.findByRole("button", { name: "Choose a recording" });
  const file = new File(["clip"], `demo${RLO}4pm.mp4`);
  await act(async () => fireEvent.change(screen.getByLabelText("Choose a recording", { selector: "input" }), { target: { files: [file] } }));
  expect(screen.getByText("Uploading demoU+202E4pm.mp4")).toBeTruthy();
  expect(screen.getByRole("progressbar", { name: "Uploading demoU+202E4pm.mp4" })).toBeTruthy();
  expect(upload.mock.calls[0][2].name).toBe(`demo${RLO}4pm.mp4`);
});

it.each([
  ["of a wrong type", `demo${RLO}4pm.exe`, 4, "“demoU+202E4pm.exe” is not a type we can open here."],
  ["that is empty", `demo${RLO}4pm.mp4`, 0, "“demoU+202E4pm.mp4” is empty."],
  ["that is too large", `demo${RLO}4pm.mp4`, 25_000_000, "“demoU+202E4pm.mp4” is 25 MB."],
])("shows it as its code when it refuses a file %s", (_, name, size, words) => {
  const said = uploadProblem("demo", { name, size })!;
  expect(said.startsWith(words)).toBe(true);
  expect(said).not.toMatch(HIDDEN);
});

const [ZWNJ, ZWJ] = [0x200c, 0x200d].map((c) => String.fromCodePoint(c));

const tag = (text: string) => [...text].map((c) => String.fromCodePoint(0xe0000 + c.charCodeAt(0))).join("");
const tagFlag = (id: string) => `\u{1f3f4}${tag(id)}\u{e007f}`;

it("leaves every ordinary name alone, in any script, with the joiners it is written with", () => {
  const persian = `\u0645\u06cc${ZWNJ}\u062e\u0648\u0627\u0647\u0645`;
  const hindi = `\u0915\u094d${ZWJ}\u0937`;
  const family = ["👩", "👩", "👧"].join(ZWJ);
  // Bengali and Kannada ra + joiner + virama + ya, Malayalam ending in virama + joiner, Persian before a space
  const bengali = `\u09b0${ZWJ}\u09cd\u09af\u09be\u09ac`;
  const kannada = `\u0cb0${ZWJ}\u0ccd\u0caf`;
  const malayalam = `\u0d05\u0d35\u0d28\u0d4d${ZWJ}`;
  const persianSpace = `\u0645\u06cc${ZWNJ} \u062e\u0648\u0627\u0647\u0645`;
  const sinhala = `\u0dc1\u0dca${ZWJ}\u0dbb\u0dd3`;
  const mongolian = `\u182e\u1823${ZWJ}`;
  // A letter with a joiner after it, in each of the other scripts
  const others = ["\u1780", "\u1000", "\u0710"].map((letter) => `${letter}${ZWNJ}${letter}`);
  const nations = ["gbeng", "gbsct", "gbwls"].map(tagFlag);
  const kanji = `\u845b\u{e0100}\u57ce`;
  const flag = `🏳\ufe0f${ZWJ}🌈`;
  const coder = `👩🏽${ZWJ}💻`;
  for (const name of ["Acme Sync", "אקמי סינק", "أكمي", "Société Générale", "株式会社アクメ", "Acme 🚀", persian, hindi, bengali, kannada, malayalam, persianSpace, sinhala, mongolian, ...others, family, flag, coder, ...nations, kanji, "Acme \u2764\ufe0f", "Acme 1\ufe0f\u20e3", "Acme\u00a0Sync"]) expect(nameText(name)).toBe(name);
});

it("shows what turns the text around or hides in it, and a joiner that joins nothing", () => {
  // Marks, embeddings, overrides and isolates; zero-width space, soft hyphen and controls
  for (const c of [0x061c, 0x200e, 0x200f, 0x202a, 0x202b, 0x202c, 0x202d, 0x202e, 0x2066, 0x2067, 0x2068, 0x2069, 0x200b, 0xad, 0x07, 0x85])
    expect(nameText(`Ac${String.fromCodePoint(c)}me`)).toBe(`AcU+${c.toString(16).toUpperCase().padStart(4, "0")}me`);
  expect(nameText(`${ZWJ}Acme`)).toBe("U+200DAcme");
  expect(nameText(`Acme${ZWNJ}`)).toBe("AcmeU+200C");
  expect(nameText(`Acme ${ZWJ} 1`)).toBe("Acme U+200D 1");
  expect(nameText(`Acme${ZWJ}${ZWJ}Sync`)).toBe("AcmeU+200DU+200DSync");
  // Two names that would look the same
  expect(nameText(`Acme${ZWJ}Sync`)).toBe("AcmeU+200DSync");
  expect(nameText(`Acme${ZWNJ}Sync`)).toBe("AcmeU+200CSync");
  expect(nameText(`Acme\u0301${ZWJ}Sync`)).toBe("Acme\u0301U+200DSync");
  expect(nameText(`\u{1f680}${ZWJ}Sync`)).toBe("\u{1f680}U+200DSync");
  expect(nameText("Acme\ufe0fSync")).toBe("AcmeU+FE0FSync");
  expect(nameText("Acme\u{e0100}Sync")).toBe("AcmeU+E0100Sync");
  expect(nameText(`Acme${tag("x")}Sync`)).toBe("AcmeU+E0078Sync");
  // A flag hides nothing else in it
  expect(nameText(tagFlag("pay"))).toBe("\u{1f3f4}U+E0070U+E0061U+E0079U+E007F");
});
