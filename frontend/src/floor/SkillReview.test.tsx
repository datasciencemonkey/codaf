import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createFakeApi } from "../api/fake";
import { fakeBundleSha256 } from "../api/fake/sha256.fake";
import type { SkillAdditionView } from "../api/types";
import { SkillReview } from "./SkillReview";

// Floorplan S5 (#223, #187): an added skill is untrusted. Its review shows every file as plain
// text with hidden characters revealed, and Approve hands back the very view it showed, only
// once every file was opened and the browser's hash of them matches bundle_sha256.

const NOW = Date.parse("2026-12-21T14:00:00Z");
const RLO = String.fromCodePoint(0x202e);
// "Variation selector" smuggling: invisible, and the validator lets them through (#223 review)
const SMUGGLED = String.fromCodePoint(0xe0100, 0xe0149, 0xe000);
const CHECK_EMOJI = String.fromCodePoint(0x2714, 0xfe0f);

/** The needsApproval review, with a hidden character in SKILL.md and the hash to match. */
async function hostileReview(): Promise<SkillAdditionView> {
  const view = await createFakeApi("needsApproval", { now: NOW }).views.getAgent();
  const review = view.pending_skills[0];
  const skill_md = review.skill_md.replace("Squash merge", `Squash${RLO} merge ${CHECK_EMOJI}${SMUGGLED}`);
  const enc = new TextEncoder();
  const files = [
    { path: "SKILL.md", bytes: enc.encode(skill_md) },
    ...review.text_files.map((f) => ({ path: f.path, bytes: enc.encode(f.text) })),
  ];
  return { ...review, skill_md, files: files.map((f) => ({ path: f.path, size: f.bytes.length, sha256: null })), bundle_sha256: fakeBundleSha256(files) };
}

/** IntersectionObserver for jsdom: a test says when a file's end comes into view. */
class SeenObserver {
  static all: SeenObserver[] = [];
  target: Element | null = null;
  constructor(private readonly onChange: (entries: Array<{ isIntersecting: boolean }>) => void) {
    SeenObserver.all.push(this);
  }
  observe(el: Element) {
    this.target = el;
  }
  disconnect() {}
  static see(path: string) {
    const io = SeenObserver.all.find((o) => o.target?.closest("details")?.textContent?.includes(path));
    act(() => io!.onChange([{ isIntersecting: true }]));
  }
}

function renderReview(addition: SkillAdditionView, blocked: string | null = null) {
  const onApprove = vi.fn();
  const { container, unmount } = render(
    <SkillReview addition={addition} blocked={blocked} canDiscard busy={false} error={null} onApprove={onApprove} onDiscard={vi.fn()} />
  );
  return { container, unmount, onApprove, approve: () => screen.getByRole("button", { name: "Approve" }) as HTMLButtonElement };
}

describe("SkillReview", () => {
  beforeEach(() => {
    SeenObserver.all = [];
    vi.stubGlobal("IntersectionObserver", SeenObserver);
  });
  afterEach(() => vi.unstubAllGlobals());

  it("shows every file as plain text, hidden characters revealed, and approves the shown bundle once every file is read", async () => {
    const addition = await hostileReview();
    const { container, onApprove, approve } = renderReview(addition);

    // Markup and links in the files stay text
    expect(container.querySelectorAll("img, a, script")).toHaveLength(0);
    expect(container.textContent).toContain("<img src=x onerror=alert(1)> [click here]");
    const chips = [...container.querySelectorAll(".fp-hidden-char")].map((c) => c.textContent);
    expect(chips).toEqual(["U+202E", "U+E0100", "U+E0149", "U+E000"]);
    expect(container.textContent).not.toContain(RLO);
    // An emoji's presentation selector is ordinary text
    expect(container.textContent).toContain(CHECK_EMOJI);
    expect(screen.getByText(/4 characters that would not show are marked/)).toBeTruthy();

    // A file counts as read once its end has been in view, not when it opens
    expect(screen.getByText("references/checklist.md").closest("summary")?.textContent).toContain("6 lines · 64 bytes");
    // A long path wraps after a slash on a phone, never mid-name (#260)
    expect(screen.getByText("references/checklist.md").innerHTML).toBe("references/<wbr>checklist.md");
    await waitFor(() => expect(screen.getByText(/^Read 0 of 2 files/)).toBeTruthy());
    SeenObserver.see("SKILL.md");
    const checklist = screen.getByText("references/checklist.md").closest("details")!;
    checklist.open = true;
    fireEvent(checklist, new Event("toggle"));
    expect(screen.getByText(/^Read 1 of 2 files/)).toBeTruthy();
    expect(approve().disabled).toBe(true);
    SeenObserver.see("references/checklist.md");
    expect(await screen.findByText("What you see here is exactly what you would approve.")).toBeTruthy();

    fireEvent.click(approve());
    expect(onApprove).toHaveBeenCalledTimes(1);
    expect(onApprove.mock.calls[0][0]).toBe(addition);
  });

  it("can't be approved when the files don't match the hash, or before there is somewhere to put it", async () => {
    const addition = await hostileReview();
    const tampered = renderReview({ ...addition, skill_md: addition.skill_md.replace("Squash", "Rebase") });
    expect(await screen.findByText(/What's shown here isn't what you'd approve/)).toBeTruthy();
    expect(tampered.approve().disabled).toBe(true);
    tampered.unmount();

    const blocked = renderReview(await hostileReview(), "Choose where skills are stored first.");
    expect(screen.getByText("Choose where skills are stored first.")).toBeTruthy();
    expect(blocked.approve().disabled).toBe(true);
  });
});
