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
    expect(named?.textContent).toBe("via MCP \u00b7 Claude Code");
    expect(named?.querySelector("bdi")?.textContent).toBe("Claude Code");
  });

  it("shows the client's name as one clipped line of text, isolated, with hidden characters shown", () => {
    const evil = badge("mcp", '<img src=x onerror="alert(1)"> and a very long name indeed');
    expect(evil?.querySelector("img")).toBeNull();
    const name = evil!.querySelector("bdi")!.textContent!;
    expect(name).toBe('<img src=x onerror="ale\u2026');
    expect(Array.from(name)).toHaveLength(24);
    // A line break folds to a space; a bidi override is shown as its code point
    const hidden = badge("mcp", "Claude\u202eCode\nX");
    expect(hidden?.querySelector("bdi")?.textContent).toBe("ClaudeU+202ECode X");
    expect(hidden?.querySelector(".fp-hidden-char")?.textContent).toBe("U+202E");
    expect(badge("mcp", " \n\t ")?.textContent).toBe("via MCP");
  });
});
