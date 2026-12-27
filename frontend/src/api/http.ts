/**
 * The one place the frontend talks HTTP (Floorplan spec §7.1, D8; #201).
 *
 * Every `fetch(`, `new EventSource(` and `new WebSocket(` in `src/` lives in this file;
 * `boundary.test.ts` fails on one anywhere else (the parked local terminal keeps its own). Resource modules (`runs.ts`, `attention.ts`, …) build on `Http`, and
 * the in-memory fake (`fake/`) swaps the `Transport` underneath them, so the client code the
 * Floor runs against the fakes is the same code it runs against the backend.
 */

/** A WebSocket, narrowed to what the app uses: Open terminal's relay (#349). */
export interface Socket {
  readonly readyState: number;
  /** A JSON control frame as text, or the owner's input as a binary frame (Take control, #350). */
  send(data: string | Uint8Array): void;
  close(code?: number, reason?: string): void;
  onopen: ((ev: Event) => void) | null;
  onmessage: ((ev: MessageEvent) => void) | null;
  onclose: ((ev: CloseEvent) => void) | null;
  onerror: ((ev: Event) => void) | null;
}

/** The browser's network surface, narrowed to what the app uses. */
export interface Transport {
  fetch(input: string, init?: RequestInit): Promise<Response>;
  /** An EventSource for `url`, or null where the browser has none (the caller falls back). */
  openStream(url: string): EventSource | null;
  /**
   * A WebSocket to this origin's `path`, binary frames as ArrayBuffers; null where the browser
   * has none. Optional: a transport without it has no sockets.
   */
  openSocket?(path: string): Socket | null;
  /** `fetch` for a request with a body worth watching: `onSent` hears how many bytes have gone. */
  upload?(input: string, init: RequestInit, onSent: (bytes: number) => void): Promise<Response>;
}

/**
 * The real network. The globals are looked up at call time, so a test's
 * `vi.stubGlobal("fetch" | "EventSource", …)` applies to every request.
 */
export const liveTransport: Transport = {
  fetch: (input, init) => fetch(input, init),
  openStream: (url) => (typeof EventSource === "undefined" ? null : new EventSource(url)),
  openSocket(path) {
    if (typeof WebSocket === "undefined") return null;
    // The page's own host only: wss under https, which the CSP's connect-src allows
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${window.location.host}${path}`);
    ws.binaryType = "arraybuffer";
    return ws;
  },
  // `fetch` cannot say how much of a body has gone, so an upload is the one XMLHttpRequest (#379)
  upload: (input, init, onSent) =>
    new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open(init.method ?? "POST", input);
      new Headers(init.headers).forEach((value, name) => xhr.setRequestHeader(name, value));
      xhr.upload.onprogress = (e) => onSent(e.loaded);
      xhr.onload = () => {
        const type = xhr.getResponseHeader("Content-Type") ?? "";
        // A Response with one of these statuses throws if it is given a body, even an empty one
        const body = [204, 205, 304].includes(xhr.status) ? null : xhr.responseText;
        resolve(new Response(body, { status: xhr.status, headers: { "Content-Type": type } }));
      };
      xhr.onerror = () => reject(new TypeError("The upload did not finish"));
      const stopped = () => reject(new DOMException("The upload was stopped", "AbortError"));
      xhr.onabort = stopped;
      if (init.signal?.aborted) return stopped();
      init.signal?.addEventListener("abort", () => xhr.abort(), { once: true });
      xhr.send(init.body as XMLHttpRequestBodyInit);
    }),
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
  /** A write whose body is a file, sent as it is. `onSent` hears how many bytes have gone. */
  upload(path: string, csrf: string, file: Blob, opts?: { onSent?: (bytes: number) => void; signal?: AbortSignal }): Promise<Response>;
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
  /** A WebSocket to this origin's `path` (`Transport.openSocket`), or null. */
  socket(path: string): Socket | null;
  /**
   * True while the last write was refused even with a fresh token, or no fresh token could be
   * read: the page's session is from before a restart and only a reload helps (#336). A later
   * write the server accepts turns it off again.
   */
  readonly restarted: boolean;
  /** Called whenever `restarted` changes. Returns the unsubscribe. */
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

/**
 * The middleware's exact words for a refused token (`backend/codaf/auth/middleware.py`; the fake
 * says the same). Exact, because a route's own 403 may echo the owner's text.
 */
export const CSRF_REFUSED_DETAIL = "Missing or invalid X-CoDAF-CSRF token";

async function refusedForCsrf(resp: Response): Promise<boolean> {
  return resp.status === 403 && (await errorDetail(resp.clone())) === CSRF_REFUSED_DETAIL;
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
  let rereading: Promise<string | null> | null = null;
  let restarted = false;
  const listeners = new Set<() => void>();

  const setRestarted = (value: boolean) => {
    if (restarted === value) return;
    restarted = value;
    for (const listener of [...listeners]) listener();
  };

  async function readToken(): Promise<string | null> {
    try {
      const resp = await get("/api/me");
      const token = record(await jsonOrNull(resp))?.csrf_token;
      return resp.ok && typeof token === "string" && token ? token : null;
    } catch {
      return null;
    }
  }

  /** One /api/me read shared by every write refused while it is in flight. */
  const freshToken = (): Promise<string | null> => {
    rereading ??= readToken().finally(() => {
      rereading = null;
    });
    return rereading;
  };

  const withToken = (init: RequestInit, token: string): RequestInit => {
    const headers = new Headers(init.headers);
    headers.set(CSRF_HEADER, token);
    return { ...init, headers };
  };

  /** A refusal's body is read from a clone; drain the original (an unread reply stays open). */
  const drain = (resp: Response) => resp.text().catch(() => "");

  /**
   * A write refused by the CSRF check is sent once more with a token read from /api/me just
   * now: after a restart the page's token may be one the server no longer issues. If that is
   * refused too, the reply says so in plain words and `restarted` turns on. The check runs
   * before the route, so the refused write never happened and the retry is safe. Only this
   * origin's paths (`/…`) carry a token at all.
   */
  async function guardedFetch(
    path: string,
    init: RequestInit = {},
    via: Transport["fetch"] = (p, i) => transport.fetch(p, i)
  ): Promise<Response> {
    const method = (init.method ?? "GET").toUpperCase();
    const own = path.startsWith("/") && !path.startsWith("//");
    if (method === "GET" || method === "HEAD" || !own) return transport.fetch(path, init);
    const given = new Headers(init.headers).get(CSRF_HEADER) ?? "";
    const sentToken = fresh !== null && stale.has(given) ? fresh : given;
    let resp = await via(path, sentToken === given ? init : withToken(init, sentToken));
    if (await refusedForCsrf(resp)) {
      await drain(resp);
      const next = await freshToken();
      if (next === null) {
        setRestarted(true);
        return restartedReply();
      }
      stale.add(sentToken);
      stale.delete(next);
      fresh = next;
      resp = await via(path, withToken(init, next));
      if (await refusedForCsrf(resp)) {
        await drain(resp);
        setRestarted(true);
        return restartedReply();
      }
    }
    setRestarted(false); // the server took this page's token
    return resp;
  }

  const send = (method: WriteMethod, path: string, csrf: string, body?: unknown) =>
    guardedFetch(path, {
      method,
      headers: mutatingHeaders(csrf),
      ...(body === undefined ? {} : { body: typeof body === "string" ? body : JSON.stringify(body) }),
    });

  return {
    transport,
    fetch: (path, init) => guardedFetch(path, init),
    get,
    send,
    upload: (path, csrf, file, { onSent = () => {}, signal } = {}) =>
      guardedFetch(
        path,
        { method: "POST", headers: { "Content-Type": "application/octet-stream", [CSRF_HEADER]: csrf }, body: file, signal },
        (p, i = {}) => (transport.upload ? transport.upload(p, i, onSent) : transport.fetch(p, i))
      ),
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
    socket: (path) => transport.openSocket?.(path) ?? null,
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
