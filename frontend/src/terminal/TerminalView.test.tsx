import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { TerminalView } from "./TerminalView";

vi.mock("../auth/webauthn", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../auth/webauthn")>();
  return {
    ...actual,
    mintTerminalWsTicket: vi.fn().mockResolvedValue("ticket-1"),
  };
});

describe("TerminalView", () => {
  it("renders SSH deep-link command, opens tabs up to capacity, and closes optimistically (A2/A3)", () => {
    render(
      <TerminalView
        maxSessions={2}
        initialTabs={[{ session_id: "term_1", ssh_command: "databricks sandbox ssh codaf-run1" }]}
      />
    );
    expect(screen.getByText(/databricks sandbox ssh codaf-run1/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /New Terminal Tab/i }));
    expect(screen.getByRole("tab", { name: "term_2" })).toBeTruthy();
    // At capacity = 2 -> button disabled with capacity hint
    const capBtn = screen.getByRole("button", { name: /Max 2 terminals/i }) as HTMLButtonElement;
    expect(capBtn.disabled).toBe(true);

    // The selected tab's chip carries is-selected (the accent-tint look that reads in dark mode)
    const chipOf = (name: string) => screen.getByRole("tab", { name }).closest(".codaf-tab-chip")!;
    expect(chipOf("term_2").classList.contains("is-selected")).toBe(true);
    expect(chipOf("term_1").classList.contains("is-selected")).toBe(false);
    fireEvent.click(screen.getByRole("tab", { name: "term_1" }));
    expect(chipOf("term_1").classList.contains("is-selected")).toBe(true);
    expect(chipOf("term_2").classList.contains("is-selected")).toBe(false);

    // Closing removes tab chip immediately
    fireEvent.click(screen.getByRole("button", { name: "Close term_2" }));
    expect(screen.queryByRole("tab", { name: "term_2" })).toBeNull();
  });

  it("never mints a WebAuthn WS ticket when wsTicketRequired is false (C1)", async () => {
    const { mintTerminalWsTicket } = await import("../auth/webauthn");
    vi.mocked(mintTerminalWsTicket).mockClear();

    const openedUrls: string[] = [];
    class FakeWS {
      static OPEN = 1;
      readyState = 1;
      onopen: (() => void) | null = null;
      onmessage: ((e: { data: string }) => void) | null = null;
      onclose: ((e: { code: number }) => void) | null = null;
      onerror: (() => void) | null = null;
      constructor(url: string) {
        openedUrls.push(url);
      }
      send() {}
      close() {}
    }
    vi.stubGlobal("WebSocket", FakeWS);
    try {
      render(
        <TerminalView
          liveWebSocket
          devMode={false}
          wsTicketRequired={false}
          csrfToken="csrf-tok"
          initialTabs={[{ session_id: "term_abcdef1234" }]}
        />
      );
      await waitFor(() => expect(openedUrls.length).toBe(1));
      expect(mintTerminalWsTicket).not.toHaveBeenCalled();
      expect(openedUrls[0]).not.toContain("ws_ticket");
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
