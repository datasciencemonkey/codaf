import { describe, expect, it, vi } from "vitest";
import { createSecureCodeClient } from "./secureCodeClient";

// The real client against the #138 endpoints. Launch's states run on the fake (Launch.test.tsx);
// these pin the wire contract the fake stands in for.

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

function stub(routes: Record<string, () => Response | Promise<Response>>) {
  const calls: { url: string; init?: RequestInit }[] = [];
  const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, init });
    const route = routes[url];
    if (!route) throw new TypeError("Failed to fetch");
    return route();
  }) as typeof fetch;
  return { calls, fetchImpl };
}

const ME = { owner_user: "owner@partner.com", csrf_token: "csrf-150" };

describe("secure-code client", () => {
  it("sends the owner's CSRF token on every POST and parses only the fields it knows", async () => {
    const { calls, fetchImpl } = stub({
      "/api/me": () => json(ME),
      "/api/auth/secure-code/start": () =>
        // A hostile or future reply carrying secrets: none of it may surface
        json({
          state: "code_shown",
          flow_id: "flow-150-abcdef",
          user_code: "WXYZ-1001",
          verification_uri: "https://ws.example.com/device/verification",
          tries_left: 3,
          device_code: "dc-SERVER-ONLY",
          access_token: "fake-at",
        }),
      "/api/auth/secure-code/confirm": () =>
        json({ state: "signed_in", renews_until: 1_900_000_000, scopes: ["all-apis"], refresh_token: "fake-rt" }),
    });
    const client = createSecureCodeClient(fetchImpl);

    const started = await client.start();
    expect(started).toEqual({
      ok: true,
      value: {
        flowId: "flow-150-abcdef",
        userCode: "WXYZ-1001",
        verificationUri: "https://ws.example.com/device/verification",
        triesLeft: 3,
      },
    });
    const confirmed = await client.confirm("flow-150-abcdef", " CONF0001 ");
    expect(confirmed).toEqual({
      ok: true,
      value: { state: "signed_in", renewsUntil: 1_900_000_000, scopes: ["all-apis"] },
    });

    const posts = calls.filter((c) => c.init?.method === "POST");
    expect(posts.map((p) => p.url)).toEqual([
      "/api/auth/secure-code/start",
      "/api/auth/secure-code/confirm",
    ]);
    for (const post of posts) {
      expect((post.init?.headers as Record<string, string>)["X-CoDAF-CSRF"]).toBe("csrf-150");
    }
    expect(JSON.parse(String(posts[1].init?.body))).toEqual({
      flow_id: "flow-150-abcdef",
      confirmation_code: "CONF0001",
    });
    // /api/me is read once and cached
    expect(calls.filter((c) => c.url === "/api/me")).toHaveLength(1);
    expect(await client.identity()).toBe("owner@partner.com");
  });

  it.each([
    [
      "the backend's error shape",
      () =>
        json(
          { error: { code: "not_enabled", message: "Not enabled.", tries_left: null, restart: false } },
          409
        ),
      { code: "not_enabled", message: "Not enabled.", triesLeft: null, restart: false },
    ],
    [
      "a 422 (bad confirmation-code format)",
      () => json({ detail: [{ msg: "pattern" }] }, 422),
      { code: "invalid_confirmation_code", triesLeft: null, restart: false },
    ],
    [
      "a middleware refusal (passkey, Origin or CSRF), not a network failure",
      () => json({ detail: "WebAuthn step-up assertion required" }, 403),
      { code: "forbidden", triesLeft: null, restart: false },
    ],
    [
      "a network failure",
      () => Promise.reject(new TypeError("Failed to fetch")),
      { code: "network", triesLeft: null, restart: false },
    ],
  ])("turns %s into a typed failure", async (_name, reply, expected) => {
    const { fetchImpl } = stub({ "/api/me": () => json(ME), "/api/auth/secure-code/start": reply });
    const result = await createSecureCodeClient(fetchImpl).start();
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.error).toMatchObject(expected);
  });

  it("adds the passkey step-up header when the backend asks for one", async () => {
    const { calls, fetchImpl } = stub({
      "/api/me": () => json({ ...ME, dev_mode: false, webauthn_active: true }),
      "/api/auth/secure-code/sign-out": () => json({ state: "signed_out", renews_until: null, scopes: [] }),
    });
    const stepUp = vi.fn(async () => "assertion-150");
    expect((await createSecureCodeClient(fetchImpl, stepUp).signOut()).ok).toBe(true);
    expect(stepUp).toHaveBeenCalledWith({
      method: "POST",
      pathWithQuery: "/api/auth/secure-code/sign-out",
      rawBody: "{}",
      csrfToken: "csrf-150",
    });
    const post = calls.find((c) => c.init?.method === "POST");
    expect((post?.init?.headers as Record<string, string>)["X-CoDAF-WebAuthn"]).toBe("assertion-150");
  });

  it("reports an unknown status reply as unavailable, never as signed in", async () => {
    const { fetchImpl } = stub({ "/api/auth/secure-code": () => json({}) });
    expect(await createSecureCodeClient(fetchImpl).status()).toEqual({
      state: "unavailable",
      renewsUntil: null,
      scopes: [],
    });
  });
});
