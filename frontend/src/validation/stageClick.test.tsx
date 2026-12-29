import { act, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { FloorShell } from "../floor/FloorShell";

// A stage pressed the moment the page shows it (#379). React runs effects some time after what it
// drew is on screen, and a press can land in between. A MutationObserver is called in exactly that gap.

const actEnvironment = globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean };
const stages = () => [...document.querySelectorAll<HTMLButtonElement>(".fp-val-station-btn")];
const named = (name: string) => stages().find((b) => b.textContent?.startsWith(name));
const shown = () => stages().filter((b) => b.getAttribute("aria-pressed") === "true").map((b) => b.querySelector(".fp-val-station-name")!.textContent);
const world = (api: FakeApi, id: string) => api.fake.world.validations.list.find((v) => v.id === id)!;

/** Presses the stage as soon as `ready` holds, before React has run the effects of that draw. */
const pressAtOnce = (name: string, ready: () => boolean) =>
  new Promise<void>((pressed) => {
    const seen = new MutationObserver(() => {
      if (!ready()) return;
      seen.disconnect();
      named(name)!.click();
      pressed();
    });
    seen.observe(document.body, { subtree: true, childList: true, attributes: true });
  });
const settle = () => act(async () => new Promise((done) => setTimeout(done, 20)));

const open = (api: FakeApi, id: string) => {
  window.history.replaceState(null, "", `#validations/${id}`);
  render(
    <ApiProvider api={api}>
      <FloorShell />
    </ApiProvider>
  );
};

beforeEach(() => {
  window.localStorage.setItem("pf-view", "validation");
  // As in a browser: inside act(), effects run at once and there is no gap
  actEnvironment.IS_REACT_ACT_ENVIRONMENT = false;
});
afterEach(() => {
  actEnvironment.IS_REACT_ACT_ENVIRONMENT = true;
  window.history.replaceState(null, "", window.location.pathname);
});

describe("a stage pressed the moment it is there", () => {
  it.each(["Describe", "Show", "Review", "Send"])("opens %s when the page has just loaded", async (name) => {
    const pressed = pressAtOnce(name, () => named(name) !== undefined);
    open(createFakeApi("validations"), "prove");
    await pressed;
    await settle();
    expect(shown()).toEqual([name]);
  });

  it("is kept when the check has just moved on to its next stage", async () => {
    const api = createFakeApi("validations");
    open(api, "type");
    await screen.findByRole("region", { name: "Your demo" });
    await settle();
    expect(shown()).toEqual(["Show"]);
    const pressed = pressAtOnce("Describe", () => named("Review")?.getAttribute("aria-current") === "step");
    const v = world(api, "type");
    v.track = "connected_isv";
    window.dispatchEvent(new Event("focus"));
    await pressed;
    await settle();
    expect(shown()).toEqual(["Describe"]);
  });

  it("gives way to the new stage when the check moves on after it", async () => {
    const api = createFakeApi("validations");
    open(api, "type");
    await screen.findByRole("region", { name: "Your demo" });
    named("Describe")!.click();
    await waitFor(() => expect(shown()).toEqual(["Describe"]));
    const v = world(api, "type");
    v.track = "connected_isv";
    window.dispatchEvent(new Event("focus"));
    await waitFor(() => expect(shown()).toEqual(["Review"]));
  });
});
