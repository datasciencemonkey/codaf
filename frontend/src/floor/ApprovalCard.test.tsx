import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { seedWorld } from "../api/fake/scenarios.fake";
import { approvalsView, runView } from "../api/fake/views.fake";
import type { ApprovalView } from "../api/types";
import type { Decision, DecisionAction } from "../state/approvalDecisions";
import { ApprovalCard, StoppedRunCard } from "./ApprovalCard";

// Floorplan S4 (#212, spec §2.8): one native card per ApprovalView kind. It shows only the
// actions the view lists, renders every agent-written string as text nodes under one
// "Agent-written text" tag, and hands the decision the very view it rendered.

const NOW = Date.parse("2026-12-21T14:02:00Z");
const world = seedWorld("needsApproval", NOW);
const approvals = approvalsView(world);
const byId = (id: string) => approvals.find((a) => a.approval_id === id)!;
const kind = (k: ApprovalView["kind"]) => approvals.find((a) => a.kind === k)!;

function renderCard(approval: ApprovalView, decision: Decision = { ok: true, verb: "allowed", launched: [] }) {
  // The card is in the Floor's Needs you (the bare URL is Home since #301)
  window.history.replaceState(null, "", "#floor");
  const onDecide = vi.fn<(a: DecisionAction) => Promise<Decision>>().mockResolvedValue(decision);
  const onOpenRun = vi.fn();
  const view = render(
    <ApprovalCard approval={approval} now={NOW} allowedHosts={["github.com"]} onDecide={onDecide} onOpenRun={onOpenRun} />
  );
  return { ...view, onDecide, onOpenRun, card: () => screen.getByRole("article") };
}

describe("ApprovalCard", () => {
  it("lists each proposed run and starts exactly that proposal; a gone run leaves only Deny; says via MCP (#346)", async () => {
    const proposal = kind("run_proposal");
    const { card, onDecide, rerender } = renderCard(proposal, { ok: true, verb: "approved", launched: [] });
    // Start, as the agent asks it ("Ready to start…?", #272): the owner's press is the approval
    expect(within(card()).getByRole("heading").textContent).toBe("Start this run?");
    expect(within(card()).getByText("validate the share")).toBeTruthy();
    expect(card().textContent).toContain("Claude Code");
    expect(card().textContent).toContain("share/");
    expect(within(card()).getByRole("link", { name: /#11/ }).getAttribute("href")).toBe("https://github.com/acme/share/issues/11");
    expect(within(card()).getByText("Agent-written text")).toBeTruthy();
    // It came in through /mcp, from a client that named itself: behind the rule, under the tag
    expect(card().querySelector(".fp-card-agent > .fp-via")?.textContent).toBe("via MCP · Agent Bricks");

    fireEvent.click(within(card()).getByRole("button", { name: "Start run" }));
    await waitFor(() => expect(onDecide).toHaveBeenCalledTimes(1));
    expect(onDecide.mock.calls[0][0]).toEqual({ type: "approve", approval: proposal });
    expect((onDecide.mock.calls[0][0] as { approval: ApprovalView }).approval).toBe(proposal);

    const gone: ApprovalView = { ...proposal, actions: ["deny"], proposal: { runs: [], unknown_issues: [12], via: "app", mcp_client: null } };
    rerender(<ApprovalCard approval={gone} now={NOW} allowedHosts={["github.com"]} onDecide={onDecide} onOpenRun={vi.fn()} />);
    expect(within(card()).queryByRole("button", { name: /Start|Approve/ })).toBeNull();
    expect(card().textContent).toContain("Issue #12 no longer exists, so this can only be denied.");
    expect(within(card()).getByRole("button", { name: "Deny" })).toBeTruthy();
    expect(card().querySelector(".fp-via")).toBeNull();
  });

  it("shows a command whole, as the text it allows, and allows it with a hold or two presses", async () => {
    const command = byId("command:1");
    const { card, onDecide } = renderCard(command);
    expect(within(card()).getByRole("heading").textContent).toBe("Allow this command?");
    // The pre holds exactly the hashed text: the "$" prompt is drawn beside it
    expect(card().querySelector("pre")?.textContent).toBe("git push --force origin main");
    expect(card().textContent).toContain("Bash · 1 line · 28 bytes · sha256 d20c97f7d082");
    expect(card().textContent).toContain("the branch has a bad merge commit");

    fireEvent.change(within(card()).getByRole("textbox", { name: "Note for the agent (optional)" }), {
      target: { value: "use a branch" },
    });
    fireEvent.click(within(card()).getByRole("button", { name: "Deny" }));
    await waitFor(() => expect(onDecide).toHaveBeenCalledWith({ type: "deny", approval: command, note: "use a branch" }));

    const hold = within(card()).getByRole("button", { name: "Hold to allow" });
    fireEvent.click(hold, { detail: 0 });
    fireEvent.click(within(card()).getByRole("button", { name: "Confirm allow" }), { detail: 0 });
    await waitFor(() => expect(onDecide).toHaveBeenCalledTimes(2));
    expect((onDecide.mock.calls[1][0] as { approval: ApprovalView }).approval).toBe(command);
  });

  it("gives a command that can never be allowed the reason and only Deny", () => {
    const { card } = renderCard(byId("command:2"));
    expect(card().textContent).toContain("This command can't be allowed: it would change PartyFact itself.");
    expect(within(card()).queryByRole("button", { name: /allow/i })).toBeNull();
    expect(within(card()).getByRole("button", { name: "Deny" })).toBeTruthy();
  });

  it("previews a tool write's arguments as plain text and allows it with one press", async () => {
    const write = kind("tool_write");
    const { card, onDecide } = renderCard(write);
    expect(within(card()).getByRole("heading").textContent).toBe("Allow this change?");
    expect(card().textContent).toContain("genie_create_space · genie-one");
    expect(card().querySelector("pre")?.textContent).toBe(write.tool_write!.arguments_preview);

    fireEvent.click(within(card()).getByRole("button", { name: "Allow" }));
    await waitFor(() => expect(onDecide).toHaveBeenCalledWith({ type: "approve", approval: write }));
  });

  it("answers a question with a plain text field", async () => {
    const question = kind("question");
    const { card, onDecide } = renderCard(question, { ok: true, verb: "answered", launched: [] });
    expect(within(card()).getByRole("heading").textContent).toBe("The agent asks:");
    expect(card().textContent).toContain("Which OAuth scope should the test use?");
    const send = within(card()).getByRole("button", { name: "Send" }) as HTMLButtonElement;
    expect(send.disabled).toBe(true);

    fireEvent.change(within(card()).getByRole("textbox", { name: "Your answer" }), { target: { value: "read:catalog" } });
    fireEvent.click(send);
    await waitFor(() => expect(onDecide).toHaveBeenCalledWith({ type: "answer", approval: question, text: "read:catalog" }));
  });

  it("reports flagged content, links to its run, and dismisses exactly the flags it showed", async () => {
    const flag = kind("flagged_content");
    const { card, onOpenRun, onDecide } = renderCard(flag, { ok: true, verb: "dismissed", launched: [] });
    expect(within(card()).getByRole("heading").textContent).toBe("Review flagged content");
    expect(card().textContent).toContain("Content from WebFetch was blocked (score 0.97).");
    expect(within(card()).queryByText("Agent-written text")).toBeNull();

    const open = within(card()).getByRole("button", { name: "Open run 04" });
    const dismiss = within(card()).getByRole("button", { name: "Dismiss" });
    expect(within(card()).getAllByRole("button")).toEqual([open, dismiss]);
    fireEvent.click(open);
    expect(onOpenRun).toHaveBeenCalledWith(flag.run_id);
    fireEvent.click(dismiss);
    await waitFor(() => expect(onDecide).toHaveBeenCalledWith({ type: "dismiss", approval: flag }));
    // What the judge is, and what it does not catch: the Guardrails sheet for this run (S6)
    expect(within(card()).getByRole("link", { name: "What the guardrails catch" }).getAttribute("href")).toBe(
      `#floor/guardrails/${flag.run_id}`
    );
  });

  it("says why a decision failed on the card and keeps the card", async () => {
    const { card } = renderCard(kind("tool_write"), { ok: false, error: "This was already decided." });
    fireEvent.click(within(card()).getByRole("button", { name: "Allow" }));
    expect((await within(card()).findByRole("alert")).textContent).toBe("This was already decided.");
    expect((within(card()).getByRole("button", { name: "Allow" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("renders hostile agent text as inert text, with hidden characters shown", () => {
    const hostile = `<img src=x onerror=alert(1)> [click](https://evil.example) **now**${String.fromCodePoint(0x202e)}evil${String.fromCodePoint(0x200b)}${String.fromCodePoint(0xe0041)}`;
    const { container } = renderCard({ ...kind("question"), question: { text: hostile } });
    expect(container.querySelector("img, a, script, strong, em")).toBeNull();
    expect(container.textContent).toContain("<img src=x onerror=alert(1)> [click](https://evil.example) **now**");
    expect(container.textContent).toContain("U+202E");
    expect(container.textContent).toContain("U+200B");
    // A Unicode tag character, the usual carrier of hidden instructions
    expect(container.textContent).toContain("U+E0041");
  });
});

describe("StoppedRunCard", () => {
  it("says why the run stopped and tries it again", async () => {
    const stopped = runView(world, world.runs.find((r) => r.state === "failed")!);
    const onDecide = vi.fn<(a: DecisionAction) => Promise<Decision>>().mockResolvedValue({ ok: true, verb: "retried", launched: [] });
    render(<StoppedRunCard run={stopped} now={NOW} onDecide={onDecide} onOpenRun={vi.fn()} />);
    const card = screen.getByRole("article");
    expect(within(card).getByRole("heading").textContent).toBe("Run stopped");
    expect(card.textContent).toContain("pytest failed: 2 tests in test_oauth.py");
    fireEvent.click(within(card).getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(onDecide).toHaveBeenCalledWith({ type: "retry", run: stopped }));
  });
});
