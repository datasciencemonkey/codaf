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
  const sent: { method: string; path: string; csrf: string | null; body?: unknown; type?: string | null }[] = [];
  const state = { token, meToken: null as string | null, meDown: false, refuse: null as Response | null };
  const transport: Transport = {
    async fetch(path, init) {
      const method = init?.method ?? "GET";
      const headers = new Headers(init?.headers);
      const csrf = headers.get("X-CoDAF-CSRF");
      sent.push({
        method,
        path,
        csrf,
        ...(init?.body === undefined ? {} : { body: init.body, type: headers.get("Content-Type") }),
      });
      if (method === "GET") {
        if (state.meDown) return json({ detail: "Service Unavailable" }, 503);
        return json({ owner_user: "owner", csrf_token: state.meToken ?? state.token });
      }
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
    const type = "application/json"; // the other headers survive the retry
    expect(b.sent).toEqual([
      { method: "POST", path: "/api/x", csrf: "before", body: '{"text":"hi"}', type },
      { method: "GET", path: "/api/me", csrf: null },
      { method: "POST", path: "/api/x", csrf: "after", body: '{"text":"hi"}', type },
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

  it("shares one /api/me read between writes refused at once", async () => {
    const b = backend("after");
    const http = createHttp(b.transport);
    const replies = await Promise.all([http.write("POST", "/api/x", "before"), http.write("POST", "/api/y", "before")]);

    expect(replies.map((r) => r.ok)).toEqual([true, true]);
    expect(b.sent.filter((s) => s.method === "GET")).toHaveLength(1);
  });

  it("calls an unreadable /api/me a restart for now, and the next accepted write clears it", async () => {
    const b = backend("after");
    b.state.meDown = true; // mid-redeploy
    const http = createHttp(b.transport);
    const heard = vi.fn();
    http.onRestarted(heard);

    expect(await http.write("POST", "/api/x", "before")).toMatchObject({ ok: false, error: RESTARTED_MESSAGE });
    expect(b.sent.map((s) => s.method)).toEqual(["POST", "GET"]); // nothing to retry with
    expect(http.restarted).toBe(true);

    b.state.meDown = false;
    expect((await http.write("POST", "/api/x", "before")).ok).toBe(true);
    expect(http.restarted).toBe(false);
    expect(heard).toHaveBeenCalledTimes(2); // on, then off
  });

  it("neither retries nor calls it a restart when a 403 is not the CSRF check", async () => {
    const b = backend();
    // A route's own refusal may echo the owner's words, "csrf" among them
    b.state.refuse = json({ detail: "Action 'csrf' is privileged" }, 403);
    const http = createHttp(b.transport);

    expect(await http.write("POST", "/api/x", "before")).toEqual({
      ok: false,
      status: 403,
      error: "Action 'csrf' is privileged",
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
