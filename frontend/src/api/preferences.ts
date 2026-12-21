import { enc, listOf, type Http, type Read, type Reply } from "./http";
import type { NewPreferenceInput, PreferenceItem } from "./types";

/** What the agent has learned: quarantined suggestions, activation and promotion (#7 invariant). */
export interface PreferencesApi {
  list(): Promise<Read<PreferenceItem[]>>;
  activate(prefId: string, csrf: string): Promise<Reply<unknown>>;
  promote(prefId: string, csrf: string): Promise<Reply<unknown>>;
  remove(prefId: string, csrf: string): Promise<Reply<unknown>>;
  /** A suggestion from the owner's browser; it starts quarantined at factory scope. */
  suggest(input: NewPreferenceInput, csrf: string): Promise<Reply<unknown>>;
}

const prefPath = (prefId: string) => `/api/preferences/${enc(prefId)}`;

export function createPreferencesApi(http: Http): PreferencesApi {
  return {
    list: () => http.read("/api/preferences", (b) => listOf<PreferenceItem>(b, "preferences")),
    activate: (prefId, csrf) => http.write("POST", `${prefPath(prefId)}/activate`, csrf),
    promote: (prefId, csrf) => http.write("POST", `${prefPath(prefId)}/promote`, csrf),
    remove: (prefId, csrf) => http.write("DELETE", prefPath(prefId), csrf),
    suggest: (input, csrf) =>
      http.write("POST", "/api/preferences/suggest", csrf, {
        team_id: "default",
        factory_id: input.factory_id,
        pref_key: input.pref_key,
        value_text: input.value_text,
        raw_signal: input.raw_signal,
        source_type: "human_prefer",
      }),
  };
}
