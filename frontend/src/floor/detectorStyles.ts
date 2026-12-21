import { useEffect } from "react";

/**
 * The detector's `.pf-det-*` rules and the `--pf-*` colours `.pf-tokens` lends it live in
 * `home/home.css` until S9 moves the detector to `cell/`. While Home exists that sheet is already
 * in the entry bundle, so this costs nothing in the app. It is loaded here, lazily and only where a
 * detector is drawn (the first-run stage, the Guardrails sheet), so the Floor's chunk does not
 * depend on Home's page styles implicitly, and so every Floor test does not pay for 1.7k lines of
 * Home CSS (vitest injects it, and every role query then runs jsdom's cascade over it).
 */
export function useDetectorStyles(): void {
  useEffect(() => {
    void import("../home/home.css");
  }, []);
}
