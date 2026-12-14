import { describe, expect, it, vi } from "vitest";
import { buildWebAuthnHeader, registerPasskey, sha256Hex, spkiToPem } from "./webauthn";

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

  it("enrolls an ES256 passkey via /register/options and attestation ceremony to /register", async () => {
    const pem = spkiToPem(new Uint8Array([48, 89, 48, 19]).buffer);
    expect(pem).toContain("-----BEGIN PUBLIC KEY-----");
    expect(pem).toContain("-----END PUBLIC KEY-----");

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({ challenge: "YWJjMTIz", rp_id: "codaf.cloud.databricksapps.com" }),
      })
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({ credential_id: "pk-new-1", registered: true }),
      });
    vi.stubGlobal("fetch", fetchMock);

    Object.defineProperty(navigator, "credentials", {
      configurable: true,
      value: {
        create: vi.fn().mockResolvedValue({
          id: "pk-new-1",
          response: {
            clientDataJSON: new TextEncoder().encode('{"type":"webauthn.create"}').buffer,
            attestationObject: new Uint8Array([0xa1, 0x63, 0x66, 0x6d, 0x74]).buffer,
          },
        }),
      },
    });

    const res = await registerPasskey({
      ownerUser: "owner-42",
      rpId: "codaf.cloud.databricksapps.com",
      csrfToken: "csrf-123",
      setupCode: "setup-999",
    });
    expect(res.registered).toBe(true);
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/auth/webauthn/register/options",
      expect.objectContaining({ method: "POST" })
    );
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/auth/webauthn/register",
      expect.objectContaining({ method: "POST" })
    );
    vi.unstubAllGlobals();
  });
});
