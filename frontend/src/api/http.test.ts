import { describe, expect, it, vi } from "vitest";
import { createConnectionsApi } from "./connections";
import { createHttp, RESTARTED_MESSAGE, type Transport } from "./http";

// #336: a restart used to change the server's CSRF secret, so every open page's next write got
// a 403 that named the header. Every write through `Http` now re-reads /api/me and tries once
// more; a write still refused then says so in plain words and tells the page to offer a reload.

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

const FLOW = { flow_id: "flow-336", user_code: "WXYZ-0336", verification_uri: "https://ws.example.com/device" };

/** A backend that accepts only `token` on writes; /api/me hands out `meToken` (else `token`). */
function backend(token = "before") {
  const sent: { method: string; path: string; csrf: string | null; body?: unknown }[] = [];
  const state = { token, meToken: null as string | null, refuse: null as Response | null };
  const transport: Transport = {
    async fetch(path, init) {
      const method = init?.method ?? "GET";
      const csrf = new Headers(init?.headers).get("X-CoDAF-CSRF");
      sent.push({ method, path, csrf, ...(init?.body === undefined ? {} : { body: init.body }) });
      if (method === "GET") return json({ owner_user: "owner", csrf_token: state.meToken ?? state.token });
      if (state.refuse) return state.refuse;
      if (csrf !== state.token) return json({ detail: "Missing or invalid X-CoDAF-CSRF token" }, 403);
      return json(path === "/api/auth/secure-code/start" ? FLOW : { saved: true });
    },
    openStream: () => null,
  };
  return { transport, sent, state };
}

describe("a write after a restart (#336)", () => {
  it("re-reads /api/me on a CSRF refusal and sends the write once more with the fresh token", async () => {
    const b = backend("after");
    const reply = await createHttp(b.transport).write("POST", "/api/x", "before", { text: "hi" });

    expect(reply).toEqual({ ok: true, status: 200, data: { saved: true } });
    expect(b.sent).toEqual([
      { method: "POST", path: "/api/x", csrf: "before", body: '{"text":"hi"}' },
      { method: "GET", path: "/api/me", csrf: null },
      { method: "POST", path: "/api/x", csrf: "after", body: '{"text":"hi"}' },
    ]);
  });

  it("sends the fresh token straight away on the page's later writes", async () => {
    const b = backend("after");
    const http = createHttp(b.transport);
    await http.write("POST", "/api/x", "before");
    b.sent.length = 0;

    // The page's session still holds the old token: the next write needs no second refusal
    expect((await http.write("PUT", "/api/y", "before")).ok).toBe(true);
    expect(b.sent).toEqual([{ method: "PUT", path: "/api/y", csrf: "after" }]);
  });

  it("says PartyFact restarted, never the header, when the fresh token is refused too", async () => {
    const b = backend("after");
    b.state.meToken = "before"; // /api/me still hands out a token the write is refused for
    const http = createHttp(b.transport);
    const heard = vi.fn();
    http.onRestarted(heard);

    const reply = await http.write("POST", "/api/x", "before");
    expect(reply).toEqual({ ok: false, status: 403, error: "PartyFact restarted. Reload the page to continue." });
    expect(RESTARTED_MESSAGE).toBe("PartyFact restarted. Reload the page to continue.");
    expect(b.sent.filter((s) => s.method === "POST")).toHaveLength(2); // retried once, no more
    expect(http.restarted).toBe(true);

    await http.write("POST", "/api/x", "before");
    expect(heard).toHaveBeenCalledTimes(1);
  });

  it("neither retries nor calls it a restart when a 403 is not the CSRF check", async () => {
    const b = backend();
    b.state.refuse = json({ detail: "Owner authentication failed" }, 403);
    const http = createHttp(b.transport);

    expect(await http.write("POST", "/api/x", "before")).toEqual({
      ok: false,
      status: 403,
      error: "Owner authentication failed",
    });
    expect(b.sent.map((s) => s.method)).toEqual(["POST"]);
    expect(http.restarted).toBe(false);
  });

  it("recovers the secure-code sign-in, which keeps its own copy of the token", async () => {
    const b = backend();
    const secure = createConnectionsApi(createHttp(b.transport)).secureCode;
    expect(await secure.identity()).toBe("owner"); // caches "before"
    b.state.token = "after"; // the restart

    expect((await secure.start()).ok).toBe(true);
    expect(b.sent.slice(1).map((s) => `${s.method} ${s.csrf}`)).toEqual(["POST before", "GET null", "POST after"]);
  });
});
