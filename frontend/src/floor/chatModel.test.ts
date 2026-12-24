import { describe, expect, it } from "vitest";
import { fakeChatView, fakeRunView } from "../api/fake/runView.fake";
import type { WorkerMessageView } from "../api/types";
import { bubbleOf, chatLink, chatWord, latestMessage } from "./chatModel";

// Open worker chats (#312; #316, #317): what a run's chat says and links, from its view only.

const HOSTS = ["github.com", "partner.cloud.databricks.com"];
const OMNI = "https://partner.cloud.databricks.com/omnigent/c/sess_44?o=7474";
const pr = { url: "https://github.com/acme/connector/pull/44", number: 44, state: "open" as const };
const shipped = (chat: Parameters<typeof fakeChatView>[0] = {}, omni: "live" | "ended" | null = "live") =>
  fakeRunView({
    state: "in_review",
    stage: "shipped",
    can_cancel: false,
    pr,
    chat: fakeChatView(chat),
    omni_session: omni ? { state: omni, url: OMNI, ended_at: omni === "ended" ? "2026-12-21T13:00:00Z" : null } : null,
  });

describe("chatWord", () => {
  it("says what the run left and that its chat is open, or closing", () => {
    expect(chatWord(shipped())).toBe("Shipped · chat open");
    expect(chatWord({ ...shipped(), pr: null, state: "done" })).toBe("No changes · chat open");
    expect(chatWord(shipped({ state: "closing" }))).toBe("Shipped · closing the chat");
    // Not open: the run's own words stand
    expect(chatWord(shipped({ state: "closed" }))).toBeNull();
    expect(chatWord(fakeRunView())).toBeNull();
  });
});

describe("chatLink", () => {
  it("is the live session while the chat is open, its read-only transcript once closed, and never a dead link", () => {
    expect(chatLink(shipped(), HOSTS)).toEqual({ label: "Chat in Omni", href: OMNI });
    expect(chatLink(shipped({ state: "closed" }, "ended"), HOSTS)).toEqual({ label: "Open in Omni", href: OMNI });
    // A session that is not live yet, a URL the contract does not allow, or none at all
    expect(chatLink(shipped({}, null), HOSTS)).toBeNull();
    expect(chatLink(shipped(), ["github.com"])).toBeNull();
    expect(chatLink({ ...shipped(), omni_session: { state: "starting", url: null, ended_at: null } }, HOSTS)).toBeNull();
    // A run with no chat keeps today's links (RunLinks)
    expect(chatLink({ ...shipped(), chat: null }, HOSTS)).toBeNull();
  });
});

describe("bubbleOf", () => {
  it("is next to the worker on a working run and an open chat, disabled with the reason, and gone once closed", () => {
    expect(bubbleOf(fakeRunView({ chat: fakeChatView({ state: "none" }) }))).toEqual({ disabled: null });
    expect(bubbleOf(shipped())).toEqual({ disabled: null });
    expect(bubbleOf(shipped({ can_message: false, message_blocked_reason: "Omni isn't answering." }))).toEqual({ disabled: "Omni isn't answering." });
    // can_message false with no reason still says it is off, in the Floor's words
    expect(bubbleOf(shipped({ can_message: false }))).toEqual({ disabled: "The worker can't take messages right now." });
    expect(bubbleOf(shipped({ state: "closed" }))).toBeNull();
    // No worker yet, or the backend reports no chat: no bubble
    expect(bubbleOf(fakeRunView({ state: "queued", stage: "queued", chat: fakeChatView({ state: "none" }) }))).toBeNull();
    expect(bubbleOf(fakeRunView())).toBeNull();
  });
});

describe("latestMessage", () => {
  it("keeps the newest message, at the furthest state it reached, from the view, the reply and the stream", () => {
    const m = (id: string, at: string, state: WorkerMessageView["state"]): WorkerMessageView => ({ message_id: id, run_id: "run_44", text: id, sent_at: at, state, reason: null, via: "app", mcp_client: null });
    const sent = m("msg_1", "2026-12-21T13:59:00Z", "sent");
    const delivered = { ...sent, state: "delivered" as const };
    expect(latestMessage(delivered, sent)).toBe(delivered);
    expect(latestMessage(sent, delivered)).toBe(delivered);
    const newer = m("msg_2", "2026-12-21T14:00:00Z", "sent");
    expect(latestMessage(delivered, newer, null)).toBe(newer);
    expect(latestMessage(null, undefined)).toBeNull();
  });
});
