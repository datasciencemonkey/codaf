import { useCallback, useEffect, useMemo, useState } from "react";
import {
  skillsClient,
  type SkillAddition,
  type SkillAdditionDetail,
  type SkillDecision,
  type SkillInput,
  type SkillsApi,
  type SkillsOutcome,
  type SkillsPage,
} from "../api/skills";
import type { Session } from "./useSession";

/** The Skills transport bound to the session's CSRF token (what the Skills screen is given). */
export function useSkillsApi(session: Session): SkillsApi {
  const { api, csrfToken } = session;
  return useMemo(() => api.skills(() => csrfToken), [api, csrfToken]);
}

/**
 * The main agent's skills (#187, #201): the page the Skills screen draws, kept fresh while the
 * bundled skills publish, and every write on it. Each write reloads the page when it ends.
 */
export interface SkillsState {
  page: SkillsPage | null;
  /** Why the page could not be read, or null. */
  loadError: string | null;
  /** Writes need the secure-code sign-in; signed out, the screen is read-only. */
  canWrite: boolean;
  load(): Promise<void>;
  saveCatalog(catalog: string): Promise<SkillsOutcome>;
  publishBundled(): Promise<SkillsOutcome>;
  addSkill(input: SkillInput): Promise<SkillsOutcome>;
  /** A pending skill's files as plain text, or null. */
  readAddition(additionId: string): Promise<SkillAdditionDetail | null>;
  decide(addition: SkillAddition, action: SkillDecision): Promise<SkillsOutcome>;
}

export function useSkills(api: SkillsApi): SkillsState {
  const client = useMemo(() => skillsClient(api), [api]);
  const [page, setPage] = useState<SkillsPage | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  const load = useCallback(async () => {
    const read = await client.page();
    if (read.ok) {
      setPage(read.page);
      setLoadError(null);
    } else {
      setLoadError(read.reachable ? "Couldn't load skills" : "Couldn't reach PartyFact");
    }
  }, [client]);

  useEffect(() => {
    void load();
  }, [load]);

  const running = page?.vendored.running === true;
  useEffect(() => {
    if (!running) return;
    const id = window.setInterval(() => void load(), 1500);
    return () => window.clearInterval(id);
  }, [running, load]);

  const reloading = useCallback(
    (write: () => Promise<SkillsOutcome>) => async () => {
      const outcome = await write();
      await load();
      return outcome;
    },
    [load]
  );

  return {
    page,
    loadError,
    canWrite: page?.signed_in === true,
    load,
    saveCatalog: (catalog) => reloading(() => client.saveCatalog(catalog))(),
    publishBundled: () => reloading(() => client.publishBundled())(),
    addSkill: (input) => reloading(() => client.add(input))(),
    readAddition: client.addition,
    decide: client.decide,
  };
}
