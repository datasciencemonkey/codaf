import { beforeEach } from "vitest";

// The app opens in the validation view (#378). Nearly every shell test is about the developer
// view, so each test starts with that choice stored, as the browser tests do (tests/cuj_matrix.py
// `developer_view`). A test about the validation view, or the default, sets or removes the key.
beforeEach(() => {
  if (typeof window !== "undefined") window.localStorage.setItem("pf-view", "developer");
});
