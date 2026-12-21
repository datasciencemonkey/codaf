import { enc, type Http, type Reply } from "./http";
import type { components } from "./schema";

/** The Sandbox setting and the owner's reusable Sandboxes (#290): every write's reply. */
export type SandboxSettingsView = components["schemas"]["SandboxSettingsView"];
export type ReusableSandboxView = components["schemas"]["ReusableSandboxView"];
export type SandboxMode = SandboxSettingsView["mode"];

/**
 * The Sandbox setting's writes (`backend/codaf/api/sandboxes.py`). Each answers the whole
 * `SandboxSettingsView`; a refusal (404: not one of yours, 409: a run is using it, signed out, …)
 * carries the backend's own plain words in `error`.
 */
export interface SandboxesApi {
  /** A new Sandbox for each run, or reuse `sandboxName`. */
  setSetting(mode: SandboxMode, sandboxName: string | null, csrf: string): Promise<Reply<SandboxSettingsView>>;
  /** Create a reusable Sandbox: the worker creates and hardens it (about half a minute). */
  create(csrf: string): Promise<Reply<SandboxSettingsView>>;
  /** Stop it; its files stay, and the next run starts it again. */
  stop(name: string, csrf: string): Promise<Reply<SandboxSettingsView>>;
  /** Delete it and its files: the only way PartyFact ever deletes one. */
  remove(name: string, csrf: string): Promise<Reply<SandboxSettingsView>>;
}

export function createSandboxesApi(http: Http): SandboxesApi {
  return {
    setSetting: (mode, sandboxName, csrf) =>
      http.write<SandboxSettingsView>(
        "PUT",
        "/api/sandboxes/setting",
        csrf,
        mode === "reuse" ? { mode, sandbox_name: sandboxName } : { mode }
      ),
    create: (csrf) => http.write<SandboxSettingsView>("POST", "/api/sandboxes", csrf),
    stop: (name, csrf) => http.write<SandboxSettingsView>("POST", `/api/sandboxes/${enc(name)}/stop`, csrf),
    remove: (name, csrf) => http.write<SandboxSettingsView>("DELETE", `/api/sandboxes/${enc(name)}`, csrf),
  };
}
