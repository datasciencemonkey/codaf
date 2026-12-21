import { enc, record, type Http, type Read, type Reply } from "./http";
import type { TerminalSessions, TerminalTab, UgTerminalStatus } from "./types";

/** The Browser Terminal's REST half (off by default; its WebSocket stays in `TerminalView`). */
export interface TerminalApi {
  sessions(): Promise<Read<TerminalSessions>>;
  ugStatus(): Promise<Read<UgTerminalStatus>>;
  setupUg(csrf: string): Promise<Reply<UgTerminalStatus>>;
  createSession(sshCommand: string | null, csrf: string): Promise<Reply<TerminalTab>>;
  closeSession(sessionId: string, csrf: string): Promise<Reply<unknown>>;
}

export function parseTerminalSessions(body: unknown): TerminalSessions {
  const b = record(body) ?? {};
  return {
    sessions: Array.isArray(b.sessions) ? (b.sessions as TerminalTab[]) : [],
    maxSessions: typeof b.max_sessions === "number" && b.max_sessions > 0 ? b.max_sessions : null,
  };
}

export function createTerminalApi(http: Http): TerminalApi {
  return {
    sessions: () => http.read("/api/terminal/sessions", parseTerminalSessions),
    ugStatus: () => http.read("/api/terminal/ug/status", (b) => b as UgTerminalStatus),
    setupUg: (csrf) => http.write<UgTerminalStatus>("POST", "/api/terminal/ug/setup", csrf, "{}"),
    createSession: (sshCommand, csrf) =>
      http.write<TerminalTab>("POST", "/api/terminal/sessions", csrf, { ssh_command: sshCommand }),
    closeSession: (sessionId, csrf) =>
      http.write("DELETE", `/api/terminal/sessions/${enc(sessionId)}`, csrf),
  };
}
