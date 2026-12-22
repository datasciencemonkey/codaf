/**
 * The one place the frontend talks HTTP (Floorplan spec §7.1, D8; #201).
 *
 * Every `fetch(` and `new EventSource(` in `src/` lives in this file; `boundary.test.ts` fails
 * on one anywhere else. Resource modules (`runs.ts`, `attention.ts`, …) build on `Http`, and
 * the in-memory fake (`fake/`) swaps the `Transport` underneath them, so the client code the
 * Floor runs against the fakes is the same code it runs against the backend.
 */

/** The browser's network surface, narrowed to what the app uses. */
export interface Transport {
  fetch(input: string, init?: RequestInit): Promise<Response>;
  /** An EventSource for `url`, or null where the browser has none (the caller falls back). */
  openStream(url: string): EventSource | null;
}

/**
 * The real network. The globals are looked up at call time, so a test's
 * `vi.stubGlobal("fetch" | "EventSource", …)` applies to every request.
 */
export const liveTransport: Transport = {
  fetch: (input, init) => fetch(input, init),
  openStream: (url) => (typeof EventSource === "undefined" ? null : new EventSource(url)),
};

/** A GET's outcome. `data` is the parsed, shape-checked body on a 2xx, else null. */
export interface Read<T> {
  status: number;
  data: T | null;
}

/** A write's outcome. `error` is the backend's `detail`, or "Request failed (HTTP n)". */
export type Reply<T> =
  | { ok: true; status: number; data: T | null }
  | { ok: false; status: number; error: string };

export type WriteMethod = "POST" | "PUT" | "DELETE";

export interface Http {
  readonly transport: Transport;
  /**
   * `transport.fetch` for every request this module does not shape itself (a stream read, the
   * secure-code client). A write goes through the CSRF recovery below (#336).
   */
  fetch(path: string, init?: RequestInit): Promise<Response>;
  /** A GET with a timeout (10 s unless given). */
  get(path: string, timeoutMs?: number): Promise<Response>;
  /** A write with the JSON content type and the `X-CoDAF-CSRF` header. */
  send(method: WriteMethod, path: string, csrf: string, body?: unknown): Promise<Response>;
  /** GET + parse: rejects only on a network error. */
  read<T>(path: string, parse: (body: unknown) => T, timeoutMs?: number): Promise<Read<T>>;
  /** send + parse: rejects only on a network error. */
  write<T = unknown>(
    method: WriteMethod,
    path: string,
    csrf: string,
    body?: unknown,
    parse?: (body: unknown) => T
  ): Promise<Reply<T>>;
  stream(url: string): EventSource | null;
  /** True once a write was refused even with a fresh token: only a reload helps now (#336). */
  readonly restarted: boolean;
  /** Called once, when `restarted` turns true. Returns the unsubscribe. */
  onRestarted(listener: () => void): () => void;
}

/** A write's words when the server refuses it even with a fresh CSRF token (#336). */
export const RESTARTED_MESSAGE = "PartyFact restarted. Reload the page to continue.";

const CSRF_HEADER = "X-CoDAF-CSRF";

/** The JSON content type plus the CSRF header the server checks on every mutating request. */
export function mutatingHeaders(csrf: string): Record<string, string> {
  return { "Content-Type": "application/json", ...(csrf ? { "X-CoDAF-CSRF": csrf } : {}) };
}

/** The backend's `detail` string, or a status line when the body has none. */
export async function errorDetail(resp: Response): Promise<string> {
  try {
    const data = await resp.json();
    if (typeof data?.detail === "string") return data.detail;
  } catch {
    // Not JSON
  }
  return `Request failed (HTTP ${resp.status})`;
}

async function jsonOrNull(resp: Response): Promise<unknown> {
  try {
    return await resp.json();
  } catch {
    return null;
  }
}

/** The CSRF check's refusal (the backend's detail names the header; the fake's says "CSRF"). */
async function refusedForCsrf(resp: Response): Promise<boolean> {
  return resp.status === 403 && /\bcsrf\b/i.test(await errorDetail(resp.clone()));
}

/** A refused write's reply in both error shapes the modules read (`detail`, `error.message`). */
function restartedReply(): Response {
  const body = { detail: RESTARTED_MESSAGE, error: { code: "restarted", message: RESTARTED_MESSAGE } };
  return new Response(JSON.stringify(body), { status: 403, headers: { "Content-Type": "application/json" } });
}

export function createHttp(transport: Transport = liveTransport): Http {
  const get = (path: string, timeoutMs = 10_000) => {
    if (typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function") {
      return transport.fetch(path, { signal: AbortSignal.timeout(timeoutMs) });
    }
    return transport.fetch(path);
  };

  // #336: the token /api/me gave on the last re-read, and the tokens it replaced. The page's
  // session keeps passing its old one, so it is swapped here rather than refused again.
  let fresh: string | null = null;
  const stale = new Set<string>();
  let restarted = false;
  const listeners = new Set<() => void>();

  async function freshToken(): Promise<string | null> {
    try {
      const resp = await get("/api/me");
      const token = record(await jsonOrNull(resp))?.csrf_token;
      return resp.ok && typeof token === "string" && token ? token : null;
    } catch {
      return null;
    }
  }

  const withToken = (init: RequestInit, token: string): RequestInit => {
    const headers = new Headers(init.headers);
    headers.set(CSRF_HEADER, token);
    return { ...init, headers };
  };

  /**
   * A write refused by the CSRF check is sent once more with a token read from /api/me just
   * now: after a restart the page's token may be one the server no longer issues. If that is
   * refused too, the reply says so in plain words and the page is told to offer a reload. The
   * check runs before the route, so the refused write never happened and the retry is safe.
   */
  async function guardedFetch(path: string, init: RequestInit = {}): Promise<Response> {
    const method = (init.method ?? "GET").toUpperCase();
    if (method === "GET" || method === "HEAD") return transport.fetch(path, init);
    const given = new Headers(init.headers).get(CSRF_HEADER) ?? "";
    const sentToken = fresh !== null && stale.has(given) ? fresh : given;
    const first = await transport.fetch(path, sentToken === given ? init : withToken(init, sentToken));
    if (!(await refusedForCsrf(first))) return first;
    // The refusal's body is never read: always drain it (an unread reply stays open in Chrome)
    await first.text().catch(() => "");
    const next = await freshToken();
    if (next !== null) {
      stale.add(sentToken);
      stale.delete(next);
      fresh = next;
      const second = await transport.fetch(path, withToken(init, next));
      if (!(await refusedForCsrf(second))) return second;
      await second.text().catch(() => "");
    }
    if (!restarted) {
      restarted = true;
      for (const listener of [...listeners]) listener();
    }
    return restartedReply();
  }

  const send = (method: WriteMethod, path: string, csrf: string, body?: unknown) =>
    guardedFetch(path, {
      method,
      headers: mutatingHeaders(csrf),
      ...(body === undefined ? {} : { body: typeof body === "string" ? body : JSON.stringify(body) }),
    });

  return {
    transport,
    fetch: guardedFetch,
    get,
    send,
    async read<T>(path: string, parse: (body: unknown) => T, timeoutMs?: number) {
      const resp = await get(path, timeoutMs);
      if (!resp.ok) return { status: resp.status, data: null };
      const body = await jsonOrNull(resp);
      return { status: resp.status, data: body === null ? null : parse(body) };
    },
    async write<T>(
      method: WriteMethod,
      path: string,
      csrf: string,
      body?: unknown,
      parse?: (body: unknown) => T
    ): Promise<Reply<T>> {
      const resp = await send(method, path, csrf, body);
      if (!resp.ok) return { ok: false, status: resp.status, error: await errorDetail(resp) };
      // Always read the body: an unread reply keeps the request open in Chrome
      const data = await jsonOrNull(resp);
      return {
        ok: true,
        status: resp.status,
        data: data === null ? null : parse ? parse(data) : (data as T),
      };
    },
    stream: (url) => transport.openStream(url),
    get restarted() {
      return restarted;
    },
    onRestarted(listener) {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
  };
}

/** A plain object, or null. Every parser starts here: a reply is untrusted until checked. */
export function record(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

/** `body[key]` when it is an array, else an empty one. */
export function listOf<T>(body: unknown, key: string): T[] {
  const list = record(body)?.[key];
  return Array.isArray(list) ? (list as T[]) : [];
}

export const enc = encodeURIComponent;
