import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ViaBadge } from "./ViaBadge";

// #346: a message or run proposal that came in through PartyFact's /mcp says so, quietly, with
// the name the MCP client gave itself. That name is self-reported: text only, isolated, clipped.

const badge = (via: "app" | "mcp" | null, mcp_client: string | null = null) =>
  render(<ViaBadge via={via} mcp_client={mcp_client} />).container.querySelector<HTMLElement>(".fp-via");

describe("ViaBadge (#346)", () => {
  it("says via MCP only for the MCP route, with the client's name when it sent one", () => {
    expect(badge(null)).toBeNull();
    expect(badge("app")).toBeNull();
    expect(badge("mcp")?.textContent).toBe("via MCP");
    const named = badge("mcp", "Claude Code");
    expect(named?.textContent).toBe("via MCP · Claude Code");
    expect(named?.querySelector("bdi")?.textContent).toBe("Claude Code");
    expect(named?.title).toContain("isn't verified");
  });

  it("shows the client's name as one clipped line of text, isolated from the words around it", () => {
    const evil = badge("mcp", '<img src=x onerror="alert(1)">\u202e\nevil\u200b client with a very long name indeed');
    expect(evil?.querySelector("img")).toBeNull();
    const name = evil!.querySelector("bdi")!.textContent!;
    // Controls and invisible formatting are spaces, folded; then clipped with an ellipsis
    expect(name).toBe('<img src=x onerror="ale…');
    expect(Array.from(name)).toHaveLength(24);
    // The tooltip has the whole cleaned name
    expect(evil!.title).toContain('<img src=x onerror="alert(1)"> evil client with a very long name indeed');
    // Nothing left after cleaning: no name
    expect(badge("mcp", "\u200b\u202e ")?.textContent).toBe("via MCP");
  });
});
