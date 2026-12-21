import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { PreferenceView } from "../api/types";
import { LearnedList } from "./LearnedList";

// Floorplan S5 (#223): what the agent is told, verbatim with hidden characters revealed, where
// it came from, and Use this (a suggestion) or Remove (asked once).

const ZWSP = String.fromCodePoint(0x200b);
const PREFS: PreferenceView[] = [
  { preference_id: "p1", text: "Always run pytest -q before a PR", origin: "learned", origin_text: null, scope_repo: null, status: "active", pref_key: "tests", scope: "all_repos" },
  {
    preference_id: "p2",
    text: `Use squash${ZWSP} merges`,
    origin: "suggested_in_chat",
    origin_text: "squash it, we always squash",
    scope_repo: "acme/connector",
    status: "suggested",
    pref_key: "merge",
    scope: "one_repo",
  },
  // A one-repo preference whose repo is no longer known (#233)
  { preference_id: "p3", text: "Rebase onto main", origin: "added_by_you", origin_text: null, scope_repo: null, status: "replaced", pref_key: "rebase", scope: "one_repo" },
  { preference_id: "p4", text: "Merge commits on acme/connector", origin: "added_by_you", origin_text: null, scope_repo: "acme/connector", status: "active", pref_key: "merge", scope: "one_repo" },
];

describe("LearnedList", () => {
  it("shows each preference with the key the agent is told it as, its origin and scope, Use this on a suggestion, and Remove asked once", () => {
    const onUse = vi.fn();
    const onRemove = vi.fn();
    render(<LearnedList preferences={PREFS} busy={null} errors={{}} onUse={onUse} onRemove={onRemove} />);
    const [active, suggested, replaced] = screen.getAllByRole("listitem");

    const meta = (li: HTMLElement) => li.querySelector(".fp-pref-meta")?.textContent;
    expect(meta(active)).toBe("tests · Learned automatically · All repos · In use");
    expect(meta(suggested)).toBe("merge · Suggested in chat · acme/connector · Not used yet");
    expect(within(suggested).getByText("U+200B")).toBeTruthy();
    expect(within(suggested).getByText("Where this came from").closest("details")?.textContent).toContain("squash it, we always squash");
    expect(meta(replaced)).toBe("rebase · Added by you · A repo no longer known · Replaced");
    // Using it replaces the one in use with the same key, for the same repo
    expect(within(suggested).getByText("Using this replaces the one in use for merge.")).toBeTruthy();
    expect(within(active).queryByRole("button", { name: "Use this" })).toBeNull();

    fireEvent.click(within(suggested).getByRole("button", { name: "Use this" }));
    expect(onUse).toHaveBeenCalledWith(PREFS[1]);
    fireEvent.click(within(active).getByRole("button", { name: "Remove" }));
    expect(onRemove).not.toHaveBeenCalled();
    fireEvent.click(within(active).getByRole("button", { name: "Confirm remove" }));
    expect(onRemove).toHaveBeenCalledWith(PREFS[0]);
  });
});
