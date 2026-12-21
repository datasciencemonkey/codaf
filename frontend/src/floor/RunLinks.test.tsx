import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { RunView } from "../api/types";
import { OmniWatch, RunLinks } from "./RunLinks";

// Floorplan S1 (#209), spec §2.3 and §8.1: each run shows its Sandbox and Omni session. A link
// appears only for a real https URL on an allowed host; until then (and after the Sandbox is
// deleted) it is plain words, never a dead link.

const HOSTS = ["github.com", "partner.cloud.databricks.com"];
const SB = "https://partner.cloud.databricks.com/sandboxes/pf-run-08";

type Link = NonNullable<RunView["sandbox"]>;

function links(
  given: (Omit<Link, "reusable"> & { reusable?: Link["reusable"] }) | null,
  over: Partial<Parameters<typeof RunLinks>[0]> = {}
) {
  const sandbox: RunView["sandbox"] = given && { reusable: false, ...given };
  const { container, unmount } = render(
    <RunLinks sandbox={sandbox} omniSession={null} traceUrl={null} allowedHosts={HOSTS} {...over} />
  );
  const text = container.textContent;
  const anchors = [...container.querySelectorAll("a")].map((a) => [a.textContent, a.getAttribute("href")]);
  unmount();
  return { text, anchors };
}

describe("RunLinks", () => {
  it("links the Sandbox only once its URL is real and allowed, and says its state otherwise", () => {
    expect(links(null)).toEqual({ text: "Sandbox not started yet", anchors: [] });
    expect(links({ name: "pf-run-08", state: "starting", url: null, deleted_at: null, reusable: null })).toEqual({ text: "Sandbox starting…", anchors: [] });
    expect(links({ name: "pf-run-08", state: "running", url: null, deleted_at: null, reusable: null })).toEqual({ text: "Sandbox running", anchors: [] });
    expect(links({ name: "pf-run-08", state: "running", url: SB, deleted_at: null, reusable: null }).anchors).toEqual([["Sandbox", SB]]);
    // A host the contract does not allow, or plain http, is never a link
    for (const url of ["https://evil.example/sandboxes/x", "http://partner.cloud.databricks.com/x"]) {
      expect(links({ name: "pf-run-08", state: "running", url, deleted_at: null, reusable: null })).toEqual({ text: "Sandbox running", anchors: [] });
    }
    const deletedAt = new Date(2026, 11, 21, 14, 2).toISOString();
    expect(links({ name: "pf-run-08", state: "deleted", url: SB, deleted_at: deletedAt, reusable: null })).toEqual({ text: "Sandbox deleted 14:02", anchors: [] });
    // The focused bay names the Sandbox
    expect(links({ name: "pf-run-08", state: "running", url: SB, deleted_at: null, reusable: null }, { detail: true }).anchors).toEqual([["Sandbox pf-run-08", SB]]);
    expect(links({ name: "pf-run-08", state: "ended", url: null, deleted_at: null, reusable: null }, { detail: true }).text).toBe("Sandbox pf-run-08 · endedNo Omni session");
  });

  it("keeps a reusable Sandbox's link after the run, until the owner deletes it (#290)", () => {
    const box = "https://partner.cloud.databricks.com/sandboxes/pf-box-1a2b3c4d5e";
    const kept = { name: "pf-box-1a2b3c4d5e", state: "ended" as const, deleted_at: null, reusable: true };
    expect(links({ ...kept, url: null })).toEqual({ text: "Sandbox kept", anchors: [] });
    expect(links({ ...kept, url: box }).anchors).toEqual([["Sandbox", box]]);
    expect(links({ ...kept, url: null }, { detail: true }).text).toBe("Sandbox pf-box-1a2b3c4d5e · kept for later runsNo Omni session");
    // A run's own Sandbox that ended is still only ended, never a link
    expect(links({ ...kept, name: "pf-run-08", url: SB, reusable: false })).toEqual({ text: "Sandbox ended", anchors: [] });
  });

  it("shows the Omni session and the trace only as far as they are real", () => {
    const sandbox = { name: "pf-run-08", state: "running" as const, url: null, deleted_at: null, reusable: null };
    // A bay leaves a null session out; the focused bay says there is none
    expect(links(sandbox).text).toBe("Sandbox running");
    expect(links(sandbox, { detail: true }).text).toBe("Sandbox pf-run-08 · runningNo Omni session");
    expect(links(sandbox, { omniSession: { state: "starting", url: null, ended_at: null } }).text).toContain("Omni session starting…");
    const live = links(sandbox, { omniSession: { state: "live", url: "https://partner.cloud.databricks.com/omni/s1", ended_at: null } });
    expect(live.anchors).toEqual([["Omni session", "https://partner.cloud.databricks.com/omni/s1"]]);
    const endedAt = new Date(2026, 11, 21, 15, 30).toISOString();
    // The session outlives its Sandbox: an ended one keeps its link (#260), plain only without one
    const ended = links(sandbox, { omniSession: { state: "ended", url: "https://partner.cloud.databricks.com/omni/s1", ended_at: endedAt } });
    expect([ended.anchors, ended.text]).toEqual([[["Omni session", "https://partner.cloud.databricks.com/omni/s1"]], "Sandbox runningOmni session · ended 15:30"]);
    expect(links(sandbox, { omniSession: { state: "ended", url: "https://evil.example/omni/s1", ended_at: endedAt } })).toEqual({ text: "Sandbox runningSession ended 15:30", anchors: [] });
    // Trace appears in the focused bay, and only for an allowed URL
    expect(links(sandbox, { detail: true, traceUrl: "https://partner.cloud.databricks.com/ml/t1" }).anchors).toEqual([["Trace", "https://partner.cloud.databricks.com/ml/t1"]]);
    expect(links(sandbox, { detail: true, traceUrl: "https://evil.example/t1" }).anchors).toEqual([]);

    // Each link opens in a new tab and says so
    render(<RunLinks sandbox={{ ...sandbox, url: SB, reusable: false }} omniSession={null} traceUrl={null} allowedHosts={HOSTS} />);
    const a = screen.getByRole("link", { name: "Sandbox (opens in a new tab)" });
    expect([a.getAttribute("target"), a.getAttribute("rel")]).toEqual(["_blank", "noopener noreferrer"]);
  });

  it("puts a live Omni session at the top of the focused bay, drawn in when it goes live (#260)", () => {
    const OMNI = "https://partner.cloud.databricks.com/omnigent/c/s1?o=1";
    const watch = (session: RunView["omni_session"], hosts = HOSTS) => <OmniWatch session={session} allowedHosts={hosts} />;
    const view = render(watch({ state: "starting", url: null, ended_at: null }));
    expect(view.container.textContent).toBe("");
    view.rerender(watch({ state: "live", url: OMNI, ended_at: null }));
    const link = screen.getByRole("link", { name: "Watch live in Omni (opens in a new tab)" });
    expect([link.getAttribute("href"), link.closest("[data-arrived]") !== null]).toEqual([OMNI, true]);
    // Ended, or on a host the contract does not allow: not here (the footer says it ended)
    view.rerender(watch({ state: "ended", url: OMNI, ended_at: null }));
    expect(view.container.textContent).toBe("");
    view.rerender(watch({ state: "live", url: OMNI, ended_at: null }, ["github.com"]));
    expect(view.container.textContent).toBe("");
  });

  it("draws a link in when the run's URL turns real, not when the allowed hosts arrive (§4.2 #6)", () => {
    const sandbox = (url: string | null) => ({ name: "pf-run-08", state: "running" as const, url, deleted_at: null, reusable: false });
    const slot = (c: HTMLElement) => c.querySelector("[data-link=sandbox]")!;
    // Hosts load after the bay: the link was already real, so it just appears
    const late = render(<RunLinks sandbox={sandbox(SB)} omniSession={null} traceUrl={null} allowedHosts={[]} />);
    late.rerender(<RunLinks sandbox={sandbox(SB)} omniSession={null} traceUrl={null} allowedHosts={HOSTS} />);
    expect(slot(late.container).hasAttribute("data-arrived")).toBe(false);
    late.unmount();
    // The Sandbox's URL arrives: its underline draws in
    const arrives = render(<RunLinks sandbox={sandbox(null)} omniSession={null} traceUrl={null} allowedHosts={HOSTS} />);
    arrives.rerender(<RunLinks sandbox={sandbox(SB)} omniSession={null} traceUrl={null} allowedHosts={HOSTS} />);
    expect(slot(arrives.container).hasAttribute("data-arrived")).toBe(true);
  });
});
