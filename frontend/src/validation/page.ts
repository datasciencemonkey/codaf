import { createContext, useContext } from "react";
import type { ValidationSettings, ValidationView } from "../api/validations";
import type { Write } from "./useValidation";

/** What every part of one validation's page works on (#379). */
export interface Page {
  id: string;
  view: ValidationView;
  write: Write;
  /** False once it was sent: everything is there to read, nothing to change. */
  editable: boolean;
  /** Null until read. */
  settings: ValidationSettings | null;
  onSettings(next: ValidationSettings): void;
}

export const PageContext = createContext<Page | null>(null);

export function usePage(): Page {
  const page = useContext(PageContext);
  if (!page) throw new Error("Outside a validation's page");
  return page;
}
