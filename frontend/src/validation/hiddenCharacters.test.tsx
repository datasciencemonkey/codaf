import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi } from "../api/fake";
import { FloorShell } from "../floor/FloorShell";
import { askMessage } from "./colleague";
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

const [ZWNJ, ZWJ] = [0x200c, 0x200d].map((c) => String.fromCodePoint(c));

it("leaves every ordinary name alone, in any script, with the joiners it is written with", () => {
  const persian = `\u0645\u06cc${ZWNJ}\u062e\u0648\u0627\u0647\u0645`;
  const hindi = `\u0915\u094d${ZWJ}\u0937`;
  const family = ["👩", "👩", "👧"].join(ZWJ);
  const flag = `🏳\ufe0f${ZWJ}🌈`;
  const coder = `👩🏽${ZWJ}💻`;
  for (const name of ["Acme Sync", "אקמי סינק", "أكمي", "Société Générale", "株式会社アクメ", "Acme 🚀", persian, hindi, family, flag, coder]) expect(nameText(name)).toBe(name);
});

it("shows what turns the text around or hides in it, and a joiner that joins nothing", () => {
  // Marks, embeddings, overrides and isolates; zero-width space, soft hyphen and controls
  for (const c of [0x061c, 0x200e, 0x200f, 0x202a, 0x202b, 0x202c, 0x202d, 0x202e, 0x2066, 0x2067, 0x2068, 0x2069, 0x200b, 0xad, 0x07, 0x85])
    expect(nameText(`Ac${String.fromCodePoint(c)}me`)).toBe(`AcU+${c.toString(16).toUpperCase().padStart(4, "0")}me`);
  expect(nameText(`${ZWJ}Acme`)).toBe("U+200DAcme");
  expect(nameText(`Acme${ZWNJ}`)).toBe("AcmeU+200C");
  expect(nameText(`Acme ${ZWJ} 1`)).toBe("Acme U+200D 1");
  expect(nameText(`Acme${ZWJ}${ZWJ}Sync`)).toBe("AcmeU+200DU+200DSync");
});
