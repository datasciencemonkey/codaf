import { describe, expect, it } from "vitest";
import { nextLine, type NextLineInput } from "./nextLine";

const calm: NextLineInput = {
  loading: false,
  unreachable: false,
  secureCode: "signed_in",
  githubConfigured: true,
  githubConnected: true,
  waiting: 0,
  paused: false,
  queued: 0,
  workerOnline: true,
  heartbeatAgeSeconds: 4,
  working: 0,
  shipped: 0,
};

describe("the Next line (Floorplan spec §2.4)", () => {
  it("names the first rule that matches, with at most one action", () => {
    const cases: [Partial<NextLineInput>, string, string | null][] = [
      [{ loading: true, waiting: 3 }, "Checking what's running…", null],
      [{ unreachable: true, waiting: 3 }, "Can't reach PartyFact.", "Try again"],
      [{ secureCode: "sign_in_again", waiting: 3 }, "Sign in again to keep runs going.", "Sign in"],
      [{ waiting: 1, githubConnected: false }, "1 run is waiting for you.", "Review"],
      [{ waiting: 3 }, "3 runs are waiting for you.", "Review"],
      [{ githubConnected: false, secureCode: "signed_out" }, "Connect GitHub so runs can open pull requests.", "Connect"],
      [{ secureCode: "signed_out" }, "Sign in with a code so runs keep going for 24 hours.", "Sign in"],
      [{ paused: true, queued: 2, working: 2 }, "New runs are paused.", "Resume"],
      [{ paused: true, queued: 0, working: 1 }, "1 run working. Nothing needed from you.", null],
      [{ workerOnline: false, heartbeatAgeSeconds: 240, working: 2 }, "Runs aren't being picked up right now. Last seen 4m ago.", null],
      [{ working: 3 }, "3 runs working. Nothing needed from you.", null],
      [{ shipped: 4 }, "Tell the agent what to validate next.", null],
      [{}, "Tell the agent what to validate first.", null],
    ];
    for (const [patch, text, action] of cases) {
      const line = nextLine({ ...calm, ...patch });
      expect([line.text, line.action?.label ?? null], JSON.stringify(patch)).toEqual([text, action]);
    }
  });
});
