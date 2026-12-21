import { describe, expect, it } from "vitest";
import {
  EXPIRED_NOTE,
  formatRenewsUntil,
  githubPollProblem,
  githubStartProblem,
  secureCodeProblem,
} from "./connectionsText";

// Spec §6.5: every sign-in problem reads in plain words, never a status code or a raw backend line.

describe("sign-in problems in plain words", () => {
  it("names what went wrong and what to do, for each way a device flow can fail", () => {
    const fail = (code: string, message = "Fixed copy from the backend.", triesLeft: number | null = null) =>
      secureCodeProblem({ code, message, triesLeft });
    expect({
      notSetUp: githubStartProblem(503),
      busy: githubStartProblem(429),
      refused: githubStartProblem(403),
      unreachable: githubStartProblem(502),
      other: githubStartProblem(400),
      declined: githubPollProblem("GitHub device flow error: access_denied"),
      expired: githubPollProblem("GitHub device flow error: expired_token"),
      unknown: githubPollProblem("Unknown or expired GitHub device flow_id"),
      unfinished: githubPollProblem("GitHub device flow error: incorrect_client_credentials"),
      notEnabled: fail("not_enabled"),
      gone: fail("flow_expired"),
      wrongCode: fail("invalid_confirmation_code", "That confirmation code didn't match.", 1),
      emptyCode: fail("invalid_confirmation_code", "Enter the confirmation code.", 3),
      ownCopy: fail("too_many_tries", "That confirmation code didn't match 3 times. Start again.", 0),
    }).toEqual({
      notSetUp: "GitHub isn't set up on this install. Ask whoever installed PartyFact.",
      busy: "GitHub is busy right now. Try again in a minute.",
      refused: "PartyFact didn't accept this request from the page. Reload it and try again.",
      unreachable: "Couldn't reach GitHub. Try again.",
      other: "Couldn't start connecting to GitHub. Try again.",
      declined: "You declined on GitHub. Start again to connect.",
      expired: EXPIRED_NOTE,
      unknown: EXPIRED_NOTE,
      unfinished: "GitHub didn't finish connecting. Start again.",
      notEnabled: "Signing in with a code isn't turned on for this workspace. Ask your admin.",
      gone: EXPIRED_NOTE,
      wrongCode: "That code didn't match. 1 try left.",
      emptyCode: "Enter the confirmation code.",
      ownCopy: "That confirmation code didn't match 3 times. Start again.",
    });
  });
});

describe("formatRenewsUntil", () => {
  it("says today, tomorrow, or the date", () => {
    const base = new Date(2026, 11, 18, 9, 0, 0);
    const at = (d: Date) => d.getTime() / 1000;
    expect(formatRenewsUntil(at(new Date(2026, 11, 18, 17, 30)), base)).toBe("17:30 today");
    expect(formatRenewsUntil(at(new Date(2026, 11, 19, 8, 5)), base)).toBe("08:05 tomorrow");
    expect(formatRenewsUntil(at(new Date(2026, 11, 21, 8, 5)), base)).toBe("08:05 on Dec 21");
  });
});
