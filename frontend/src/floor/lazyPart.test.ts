import { afterEach, expect, it } from "vitest";
import { lazyPart } from "./lazyPart";

afterEach(() => document.head.querySelectorAll("link").forEach((l) => l.remove()));

it("asks again for a stylesheet that failed before it tries the part again: Vite asks only once (#394)", async () => {
  const sheet = () => document.head.querySelector<HTMLLinkElement>("link")!;
  let reads = 0;
  // As Vite's import() does: the sheet is linked on the first call only, and its failure fails it
  const part = lazyPart(async () => {
    reads += 1;
    if (reads > 1) return "the screens";
    const link = Object.assign(document.createElement("link"), { rel: "stylesheet", href: "/assets/screens.css" });
    document.head.append(link);
    await new Promise((_, reject) => link.addEventListener("error", () => reject(new Error("Unable to preload CSS"))));
    return "never";
  });

  const first = part.load();
  await new Promise((r) => setTimeout(r, 0));
  const broken = sheet();
  broken.dispatchEvent(new Event("error"));
  await expect(first).rejects.toThrow("Unable to preload CSS");

  // Still broken: the part is not even asked for, or it would be drawn with no styles
  const second = part.load();
  expect(sheet()).not.toBe(broken);
  expect(sheet().href).toBe(broken.href);
  sheet().dispatchEvent(new Event("error"));
  await expect(second).rejects.toThrow("Couldn't load");
  expect(reads).toBe(1);

  const third = part.load();
  sheet().dispatchEvent(new Event("load"));
  await expect(third).resolves.toBe("the screens");
  expect(part.loaded).toBe("the screens");
  expect(document.head.querySelectorAll("link")).toHaveLength(1);
});
