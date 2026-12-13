import { describe, expect, it, vi } from "vitest";
import { buildWebAuthnHeader, sha256Hex } from "./webauthn";

describe("Browser WebAuthn Client", () => {
  it("hashes raw body with SHA-256 and builds base64url X-CoDAF-WebAuthn assertion header", async () => {
    const hash = await sha256Hex('{"ok":true}');
    expect(hash).toHaveLength(64);

    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ challenge: "YWJjMTIz", rp_id: "codaf.cloud.databricksapps.com" }),
    });
    vi.stubGlobal("fetch", fetchMock);

    const fakeCred = {
      id: "passkey-1",
      response: {
        clientDataJSON: new TextEncoder().encode('{"type":"webauthn.get"}').buffer,
        authenticatorData: new Uint8Array([1, 2, 3, 4]).buffer,
        signature: new Uint8Array([9, 8, 7]).buffer,
      },
    };
    Object.defineProperty(navigator, "credentials", {
      configurable: true,
      value: { get: vi.fn().mockResolvedValue(fakeCred) },
    });

    const header = await buildWebAuthnHeader({
      method: "POST",
      pathWithQuery: "/api/factories",
      rawBody: '{"ok":true}',
      csrfToken: "csrf-123",
    });
    expect(header.length).toBeGreaterThan(20);
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/auth/webauthn/challenge",
      expect.objectContaining({ method: "POST" })
    );
    vi.unstubAllGlobals();
  });
});
