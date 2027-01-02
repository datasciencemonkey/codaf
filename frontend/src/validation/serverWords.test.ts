// @vitest-environment node
import { expect, it } from "vitest";
import agentState from "../../../backend/codaf/validation/agent_state.py?raw";
import fileChecks from "../../../backend/codaf/validation/file_checks.py?raw";
import nextStep from "../../../backend/codaf/validation/next_step.py?raw";
import serverWords from "../../../backend/codaf/validation/interview_words.py?raw";
import { LIST_WORDS } from "../api/fake/interview.fake";
import { AGAIN } from "../api/fake/validations.fake";
import { FRAMEWORK_PAGE, reviewedAgainst, REVIEWS_PAGE } from "./framework";
import { TAKEN_OUT } from "./InterviewCard";
import { PARTNER_TYPES } from "./words";

// Words that the server and the page both have. In node, because only there may a test read a file outside frontend/.

it("says what the review is based on in the agent's own words, for every type", () => {
  const server = agentState.replace(/"\s*\n\s*"/g, "");
  for (const type of [null, ...PARTNER_TYPES.map((t) => t.id)]) expect(server).toContain(`"${reviewedAgainst(type)}"`);
  for (const page of [FRAMEWORK_PAGE, REVIEWS_PAGE]) expect(server).toContain(`"${page}"`);
});

it("has the lines of the card (#568) in the server's own words on the fake backend", () => {
  for (const [fact, words] of Object.entries(LIST_WORDS)) expect(serverWords).toContain(`"${fact}": "${words}"`);
});

it("knows what the server puts in place of a token in a name", () => {
  expect(/^TAKEN_OUT.*= "(.*)"$/m.exec(fileChecks)?.[1]).toBe(TAKEN_OUT);
});

it("says why a new check compares again in the server's own words on the fake backend (#464)", () => {
  expect(nextStep).toContain(`"${AGAIN}"`);
});
