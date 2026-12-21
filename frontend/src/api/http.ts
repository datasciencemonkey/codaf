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
}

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

export function createHttp(transport: Transport = liveTransport): Http {
  const get = (path: string, timeoutMs = 10_000) => {
    if (typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function") {
      return transport.fetch(path, { signal: AbortSignal.timeout(timeoutMs) });
    }
    return transport.fetch(path);
  };

  const send = (method: WriteMethod, path: string, csrf: string, body?: unknown) =>
    transport.fetch(path, {
      method,
      headers: mutatingHeaders(csrf),
      ...(body === undefined ? {} : { body: typeof body === "string" ? body : JSON.stringify(body) }),
    });

  return {
    transport,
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
