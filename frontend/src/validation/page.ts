import { createContext, useContext } from "react";
import type { ValidationSettings, ValidationView } from "../api/validations";
import type { ApiError } from "../api/views";
import type { Script } from "./usePlan";
import type { Write } from "./useValidation";

/** What every part of one validation's page works on (#379). */
export interface Page {
  id: string;
  view: ValidationView;
  write: Write;
  /** Reads the validation again: a package write answers with the package, not with this. */
  read(): void;
  /** The points of the last "Confirm the rest" (#532). They go with the page. */
  atOnce: readonly string[];
  setAtOnce(ids: readonly string[]): void;
  /** What the step says while its card is open (#568): the server knows only which step it is. Null: the server's own words. */
  stepWords: string | null;
  setStepWords(words: string | null): void;
  /** The package on screen is no longer the one that would be sent. */
  older: boolean;
  setOlder(older: boolean): void;
  /** What to record (#568). */
  script: Script;
  /** False once it was sent: everything is there to read, nothing to change. */
  editable: boolean;
  /** Null until read; `settingsError` says why it is still null, and `readSettings` tries again. */
  settings: ValidationSettings | null;
  settingsError: ApiError | null;
  readSettings(): void;
  onSettings(next: ValidationSettings): void;
}

export const PageContext = createContext<Page | null>(null);

export function usePage(): Page {
  const page = useContext(PageContext);
  if (!page) throw new Error("Outside a validation's page");
  return page;
}
