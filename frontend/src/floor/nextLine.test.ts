import { describe, expect, it } from "vitest";
import { nextLine, type NextLineInput } from "./nextLine";

const calm: NextLineInput = {
  loading: false,
  unreachable: false,
  background: "on",
  github: "connected",
  waiting: 0,
  paused: false,
  queued: 0,
  workerOnline: true,
  lastSeenSeconds: 4,
  working: 0,
  shipped: 0,
};

describe("the Next line (Floorplan spec §2.4)", () => {
  it("names the first rule that matches, with at most one action", () => {
    const cases: [Partial<NextLineInput>, string, string | null][] = [
      [{ loading: true, waiting: 3 }, "Checking what's running…", null],
      [{ unreachable: true, waiting: 3 }, "Can't reach PartyFact.", "Try again"],
      [{ background: "expired", waiting: 3 }, "Sign in again to keep runs going.", "Sign in"],
      [{ waiting: 1, github: "disconnected" }, "1 run is waiting for you.", "Review"],
      [{ waiting: 3 }, "3 runs are waiting for you.", "Review"],
      [{ github: "disconnected", background: "off" }, "Connect GitHub so runs can open pull requests.", "Connect"],
      [{ background: "off" }, "Sign in with a code so runs keep going for 24 hours.", "Sign in"],
      [{ background: "unavailable", github: "not_set_up", working: 1 }, "1 run working. Nothing needed from you.", null],
      // GitHub not set up holds every queued run (#258), and connecting is not the owner's to do
      [{ github: "not_set_up", queued: 2, working: 3, background: "off", paused: true }, "GitHub isn't set up on this install, so queued runs can't start.", null],
      // A sign-in already underway is not asked for again
      [{ background: "pending" }, "Tell the agent what to validate first.", null],
      [{ paused: true, queued: 2, working: 2 }, "New runs are paused.", "Resume"],
      [{ paused: true, queued: 0, working: 1 }, "1 run working. Nothing needed from you.", null],
      [{ workerOnline: false, lastSeenSeconds: 240, working: 2 }, "Runs aren't being picked up right now. Last seen 4m ago.", null],
      [{ working: 3 }, "3 runs working. Nothing needed from you.", null],
      [{ shipped: 4 }, "Tell the agent what to validate next.", null],
      [{}, "Tell the agent what to validate first.", null],
      // Rule 10: the tutorial's step, once nothing earlier applies
      [{ firstRun: "Ask the agent to validate a repo." }, "Ask the agent to validate a repo.", null],
      [{ firstRun: "Ask the agent to validate a repo.", github: "disconnected" }, "Connect GitHub so runs can open pull requests.", "Connect"],
      // The first-run stage draws both sign-ins inline: the line names the step and the cards act
      [{ firstRun: "Connect Databricks and GitHub to start.", firstRunInline: true, background: "off" }, "Connect Databricks and GitHub to start.", null],
      [{ firstRun: "Connect Databricks and GitHub to start.", firstRunInline: true, waiting: 1 }, "1 run is waiting for you.", "Review"],
    ];
    for (const [patch, text, action] of cases) {
      const line = nextLine({ ...calm, ...patch });
      expect([line.text, line.action?.label ?? null], JSON.stringify(patch)).toEqual([text, action]);
    }
  });
});
