import { createHttpApi, type PartyFactApi } from "../client";
import { createFakeBackend, type FakeBackend } from "./backend.fake";
import type { ScenarioName } from "./scenarios.fake";

export { createFakeBackend, type FakeBackend } from "./backend.fake";
export { SCENARIOS, isScenario, type ScenarioName } from "./scenarios.fake";

/** The real API client on the in-memory backend, plus the backend to steer it. */
export interface FakeApi extends PartyFactApi {
  readonly fake: FakeBackend;
}

/**
 * The PartyFact API on a fake scenario (Floorplan spec §7.3). The client code is the real one:
 * only the transport under it is in memory. Development builds select it with
 * `#floor?fake=<scenario>`; tests pass it to `ApiProvider`.
 */
export function createFakeApi(scenario: ScenarioName, opts: { now?: number } = {}): FakeApi {
  const fake = createFakeBackend(scenario, opts);
  return { ...createHttpApi(fake.transport), fake };
}

/** Advance a fake every `everyMs` of real time, so a development screen keeps moving. */
export function autoAdvance(api: FakeApi, everyMs = 1000): () => void {
  const id = window.setInterval(() => api.fake.advance(everyMs), everyMs);
  return () => window.clearInterval(id);
}
