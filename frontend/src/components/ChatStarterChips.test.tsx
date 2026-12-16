import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ChatStarterChips, STARTER_PROMPTS } from "./ChatStarterChips";

// Issue #114: the empty Chat offers one-tap starters for whichever mode is selected.

const chips = () =>
  within(screen.getByTestId("chat-starters")).getAllByRole("button") as HTMLButtonElement[];

describe("ChatStarterChips", () => {
  it("offers 3-4 concise read-only workspace questions in Ask Genie mode", () => {
    render(<ChatStarterChips mode="ask_genie" onSelectPrompt={() => {}} />);

    const labels = chips().map((b) => b.textContent);
    expect(labels.length).toBeGreaterThanOrEqual(3);
    expect(labels.length).toBeLessThanOrEqual(4);
    expect(labels).toEqual([...STARTER_PROMPTS.ask_genie]);
    expect(labels).toContain("Summarize my recent Genie One workspace activity");
    expect(labels).toContain("What's on my calendar today?");
    for (const coding of STARTER_PROMPTS.plan_coding) expect(labels).not.toContain(coding);
    expect(screen.getByRole("list", { name: "Ask Genie starter prompts" })).toBeTruthy();
  });

  it("offers 3-4 scoped engineering tasks in Plan Coding mode", () => {
    render(<ChatStarterChips mode="plan_coding" onSelectPrompt={() => {}} />);

    const labels = chips().map((b) => b.textContent);
    expect(labels.length).toBeGreaterThanOrEqual(3);
    expect(labels.length).toBeLessThanOrEqual(4);
    expect(labels).toEqual([...STARTER_PROMPTS.plan_coding]);
    expect(labels).toContain("Add health & readiness metrics to the FastAPI backend");
    for (const genie of STARTER_PROMPTS.ask_genie) expect(labels).not.toContain(genie);
    expect(screen.getByRole("list", { name: "Plan Coding starter prompts" })).toBeTruthy();
  });

  it("keeps every starter short enough to scan at a glance", () => {
    for (const prompt of [...STARTER_PROMPTS.ask_genie, ...STARTER_PROMPTS.plan_coding]) {
      expect(prompt.length).toBeLessThanOrEqual(72);
      expect(prompt).toBe(prompt.trim());
    }
  });

  it("hands the exact prompt text to onSelectPrompt with one tap", () => {
    const onSelectPrompt = vi.fn();
    render(<ChatStarterChips mode="plan_coding" onSelectPrompt={onSelectPrompt} />);

    const target = chips()[1];
    fireEvent.click(target);
    expect(onSelectPrompt).toHaveBeenCalledTimes(1);
    expect(onSelectPrompt).toHaveBeenCalledWith(STARTER_PROMPTS.plan_coding[1]);
  });

  it("renders type=button chips so a tap never submits the surrounding composer form", () => {
    const onSubmit = vi.fn((e: React.FormEvent) => e.preventDefault());
    render(
      <form onSubmit={onSubmit}>
        <ChatStarterChips mode="ask_genie" onSelectPrompt={() => {}} />
      </form>
    );

    for (const chip of chips()) expect(chip.type).toBe("button");
    fireEvent.click(chips()[0]);
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("swaps the chips when the mode switches", () => {
    const { rerender } = render(<ChatStarterChips mode="ask_genie" onSelectPrompt={() => {}} />);
    expect(screen.getByTestId("chat-starters").dataset.mode).toBe("ask_genie");

    rerender(<ChatStarterChips mode="plan_coding" onSelectPrompt={() => {}} />);
    expect(screen.getByTestId("chat-starters").dataset.mode).toBe("plan_coding");
    expect(chips().map((b) => b.textContent)).toEqual([...STARTER_PROMPTS.plan_coding]);
  });
});
