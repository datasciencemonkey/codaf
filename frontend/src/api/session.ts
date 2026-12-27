import { errorDetail, record, type Http, type Reply } from "./http";
import type { Me } from "./types";

export interface SessionApi {
  /** `GET /api/me`. A non-2xx carries the backend's detail; a network or JSON error rejects. */
  me(): Promise<Reply<Me>>;
}

export function parseMe(body: unknown): Me {
  const b = record(body) ?? {};
  return {
    csrfToken: String(b.csrf_token ?? ""),
    devMode: Boolean(b.dev_mode),
    developerMode: b.developer_mode === true,
    ownerUser: b.owner_user ? String(b.owner_user) : null,
    appHost: b.app_host ? String(b.app_host) : null,
  };
}

export function createSessionApi(http: Http): SessionApi {
  return {
    async me() {
      const resp = await http.get("/api/me");
      if (!resp.ok) return { ok: false, status: resp.status, error: await errorDetail(resp) };
      return { ok: true, status: resp.status, data: parseMe(await resp.json()) };
    },
  };
}
