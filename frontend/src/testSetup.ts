import { configure } from "@testing-library/react";
import { beforeEach, vi } from "vitest";

// The first full render of a file takes 1.3 to 1.5 s on a busy machine, and `findBy` and `waitFor` give up after 1 s (#515).
// Stay under Vitest's own 5 s: then what fails says which element was missing, and not only that the time was over.
configure({ asyncUtilTimeout: 3000 });

// The app opens in the validation view (#378). Nearly every shell test is about the developer
// view, so each test starts with that choice stored, as the browser tests do (tests/cuj_matrix.py
// `developer_view`). A test about the validation view, or the default, sets or removes the key.
beforeEach(() => {
  if (typeof window !== "undefined") window.localStorage.setItem("pf-view", "developer");
});

// The developer screens are a chunk that loads when they are first shown (#394). A test that draws
// the shell has them loaded already, so it is about the screens and not about the wait. The wait,
// a failed load and a partner's browser are in floor/developerScreens.test.tsx.
vi.mock("./editions", async (original) => {
  const editions = await original<typeof import("./editions")>();
  await editions.developerView.load();
  return editions;
});
