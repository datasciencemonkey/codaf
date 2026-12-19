import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SecureCodeSignIn, formatRenewsUntil } from "./SecureCodeSignIn";

type Reply = { status?: number; body: unknown };

function json({ status = 200, body }: Reply): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const SIGNED_OUT = { state: "signed_out", renews_until: null, scopes: [] };
const CODE_SHOWN = {
  state: "code_shown",
  flow_id: "flow-abc-123456",
  user_code: "WXYZ-1234",
  verification_uri: "https://ws.cloud.databricks.com/device/verification",
  expires_in: 600,
  tries_left: 3,
};
const NOW = new Date(2026, 11, 18, 14, 5, 0);
const SIGNED_IN = {
  state: "signed_in",
  renews_until: NOW.getTime() / 1000 + 24 * 3600,
  scopes: ["all-apis", "offline_access"],
};

function setup(routes: Record<string, Reply[]>) {
  const calls: { url: string; init?: RequestInit }[] = [];
  const fetchImpl = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, init });
    const queue = routes[url];
    if (!queue || queue.length === 0) throw new Error(`unexpected fetch ${url}`);
    return json(queue.length > 1 ? queue.shift()! : queue[0]);
  });
  const mutatingHeaders = vi.fn(async () => ({
    "Content-Type": "application/json",
    "X-CoDAF-CSRF": "csrf-1",
  }));
  render(
    <SecureCodeSignIn
      fetchImpl={fetchImpl as unknown as typeof fetch}
      mutatingHeaders={mutatingHeaders}
      now={() => NOW}
    />
  );
  return { calls, fetchImpl, mutatingHeaders };
}

afterEach(() => cleanup());

describe("SecureCodeSignIn header control (#138)", () => {
  it("shows the sign-in button when signed out", async () => {
    setup({ "/api/auth/secure-code": [{ body: SIGNED_OUT }] });
    const btn = await screen.findByRole("button", { name: "Sign in with secure code" });
    expect(btn).toBeTruthy();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("renders nothing when the backend reports secure-code sign-in unavailable", async () => {
    const { fetchImpl } = setup({
      "/api/auth/secure-code": [{ body: { state: "unavailable", renews_until: null } }],
    });
    await waitFor(() => expect(fetchImpl).toHaveBeenCalled());
    expect(screen.queryByTestId("secure-code-signin")).toBeNull();
  });

  it("renders nothing when the status request fails", async () => {
    const { fetchImpl } = setup({
      "/api/auth/secure-code": [
        { status: 503, body: { error: { code: "unavailable", message: "x" } } },
      ],
    });
    await waitFor(() => expect(fetchImpl).toHaveBeenCalled());
    expect(screen.queryByTestId("secure-code-signin")).toBeNull();
  });

  it("walks the two-code flow: user code, verification URL, then the confirmation code", async () => {
    const { calls, mutatingHeaders } = setup({
      "/api/auth/secure-code": [{ body: SIGNED_OUT }],
      "/api/auth/secure-code/start": [{ body: CODE_SHOWN }],
      "/api/auth/secure-code/confirm": [{ body: SIGNED_IN }],
    });
    fireEvent.click(await screen.findByRole("button", { name: "Sign in with secure code" }));

    const dialog = await screen.findByRole("dialog", { name: "Sign in with secure code" });
    expect(dialog.textContent).toContain("WXYZ-1234");
    const link = screen.getByRole("link", { name: CODE_SHOWN.verification_uri });
    expect(link.getAttribute("href")).toBe(CODE_SHOWN.verification_uri);
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toContain("noopener");
    expect(dialog.textContent).toContain("Paste the confirmation code");

    fireEvent.change(screen.getByLabelText("Confirmation code"), {
      target: { value: " CONF0001 " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Finish sign-in" }));

    await screen.findByTestId("secure-code-signed-in");
    const confirm = calls.find((c) => c.url === "/api/auth/secure-code/confirm")!;
    expect(confirm.init?.method).toBe("POST");
    expect(JSON.parse(String(confirm.init?.body))).toEqual({
      flow_id: "flow-abc-123456",
      confirmation_code: "CONF0001",
    });
    expect((confirm.init?.headers as Record<string, string>)["X-CoDAF-CSRF"]).toBe("csrf-1");
    const startCall = calls.find((c) => c.url === "/api/auth/secure-code/start")!;
    expect(startCall.init?.method).toBe("POST");
    expect(mutatingHeaders).toHaveBeenCalledTimes(2);
    expect(screen.getByTestId("secure-code-signed-in").textContent).toContain(
      "renews until 14:05 tomorrow"
    );
  });

  it("keeps the code on a wrong confirmation code and shows the tries left", async () => {
    setup({
      "/api/auth/secure-code": [{ body: SIGNED_OUT }],
      "/api/auth/secure-code/start": [{ body: CODE_SHOWN }],
      "/api/auth/secure-code/confirm": [
        {
          status: 400,
          body: {
            error: {
              code: "invalid_confirmation_code",
              message: "That confirmation code didn't match. Check it and try again.",
              tries_left: 2,
              restart: false,
            },
          },
        },
      ],
    });
    fireEvent.click(await screen.findByRole("button", { name: "Sign in with secure code" }));
    await screen.findByRole("dialog");
    fireEvent.change(screen.getByLabelText("Confirmation code"), { target: { value: "WRONG" } });
    fireEvent.click(screen.getByRole("button", { name: "Finish sign-in" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("didn't match");
    expect(alert.textContent).toContain("2 tries left");
    expect(screen.getByRole("dialog").textContent).toContain("WXYZ-1234");
    expect(screen.getByRole("button", { name: "Finish sign-in" })).toBeTruthy();
  });

  it("offers Start again when the flow must restart", async () => {
    setup({
      "/api/auth/secure-code": [{ body: SIGNED_OUT }],
      "/api/auth/secure-code/start": [{ body: CODE_SHOWN }],
      "/api/auth/secure-code/confirm": [
        {
          status: 400,
          body: {
            error: {
              code: "too_many_tries",
              message: "That confirmation code didn't match 3 times. Start again.",
              tries_left: 0,
              restart: true,
            },
          },
        },
      ],
    });
    fireEvent.click(await screen.findByRole("button", { name: "Sign in with secure code" }));
    await screen.findByRole("dialog");
    fireEvent.change(screen.getByLabelText("Confirmation code"), { target: { value: "WRONG" } });
    fireEvent.click(screen.getByRole("button", { name: "Finish sign-in" }));
    expect((await screen.findByRole("alert")).textContent).toContain("3 times");
    expect(screen.queryByLabelText("Confirmation code")).toBeNull();
    expect(screen.queryByText("WXYZ-1234")).toBeNull();
    expect(screen.getByRole("button", { name: "Start again" })).toBeTruthy();
  });

  it("names the admin setting when device code is not enabled", async () => {
    const message =
      "Device code sign-in isn't enabled on this workspace. A workspace admin can turn it on in Workspace settings → Previews → Device code authorization.";
    setup({
      "/api/auth/secure-code": [{ body: SIGNED_OUT }],
      "/api/auth/secure-code/start": [
        {
          status: 409,
          body: { error: { code: "not_enabled", message, tries_left: null, restart: false } },
        },
      ],
    });
    fireEvent.click(await screen.findByRole("button", { name: "Sign in with secure code" }));
    const note = await screen.findByTestId("secure-code-not-enabled");
    expect(note.textContent).toContain("Workspace settings → Previews → Device code authorization");
  });

  it("shows a retryable error when the backend can't be reached", async () => {
    setup({
      "/api/auth/secure-code": [{ body: SIGNED_OUT }],
      "/api/auth/secure-code/start": [
        {
          status: 502,
          body: {
            error: {
              code: "idp_error",
              message: "Couldn't reach the workspace sign-in service. Try again.",
              tries_left: null,
              restart: false,
            },
          },
        },
      ],
    });
    fireEvent.click(await screen.findByRole("button", { name: "Sign in with secure code" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Couldn't reach");
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
  });

  it("signs out from the signed-in panel", async () => {
    const { calls } = setup({
      "/api/auth/secure-code": [{ body: SIGNED_IN }],
      "/api/auth/secure-code/sign-out": [{ body: SIGNED_OUT }],
    });
    fireEvent.click(await screen.findByTestId("secure-code-signed-in"));
    const dialog = await screen.findByRole("dialog");
    expect(dialog.textContent).toContain("all-apis");
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await screen.findByRole("button", { name: "Sign in with secure code" });
    expect(calls.some((c) => c.url === "/api/auth/secure-code/sign-out")).toBe(true);
  });

  it("asks to sign in again after the 24 h session ends", async () => {
    setup({
      "/api/auth/secure-code": [{ body: { state: "sign_in_again", renews_until: null } }],
      "/api/auth/secure-code/start": [{ body: CODE_SHOWN }],
    });
    fireEvent.click(await screen.findByRole("button", { name: "Sign in again" }));
    expect((await screen.findByRole("dialog")).textContent).toContain("WXYZ-1234");
  });

  it("closes the panel with Escape", async () => {
    setup({
      "/api/auth/secure-code": [{ body: SIGNED_OUT }],
      "/api/auth/secure-code/start": [{ body: CODE_SHOWN }],
    });
    fireEvent.click(await screen.findByRole("button", { name: "Sign in with secure code" }));
    await screen.findByRole("dialog");
    await act(async () => {
      fireEvent.keyDown(document, { key: "Escape" });
    });
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("SecureCodeSignIn review fixes (#138)", () => {
  it("explains a rejected confirmation code format instead of a network error", async () => {
    setup({
      "/api/auth/secure-code": [{ body: SIGNED_OUT }],
      "/api/auth/secure-code/start": [{ body: CODE_SHOWN }],
      "/api/auth/secure-code/confirm": [
        { status: 422, body: { error: { code: "VALIDATION_ERROR", message: "x" } } },
      ],
    });
    fireEvent.click(await screen.findByRole("button", { name: "Sign in with secure code" }));
    await screen.findByRole("dialog");
    fireEvent.change(screen.getByLabelText("Confirmation code"), { target: { value: "AB_C" } });
    fireEvent.click(screen.getByRole("button", { name: "Finish sign-in" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("letters, digits and hyphens");
    expect(screen.getByLabelText("Confirmation code")).toBeTruthy();
  });

  it("retries the sign-out, not a new sign-in, after a failed sign-out", async () => {
    const { calls } = setup({
      "/api/auth/secure-code": [{ body: SIGNED_IN }],
      "/api/auth/secure-code/sign-out": [
        { status: 502, body: { error: { code: "x", message: "Couldn't sign out." } } },
        { body: SIGNED_OUT },
      ],
    });
    fireEvent.click(await screen.findByTestId("secure-code-signed-in"));
    fireEvent.click(await screen.findByRole("button", { name: "Sign out" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Couldn't sign out");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await screen.findByRole("button", { name: "Sign in with secure code" });
    expect(calls.filter((c) => c.url === "/api/auth/secure-code/start")).toEqual([]);
    expect(calls.filter((c) => c.url === "/api/auth/secure-code/sign-out")).toHaveLength(2);
  });

  it("names the signed-in trigger with its renew time", async () => {
    setup({ "/api/auth/secure-code": [{ body: SIGNED_IN }] });
    const pill = await screen.findByRole("button", {
      name: "Signed in, renews until 14:05 tomorrow",
    });
    expect(pill).toBeTruthy();
  });

  it("does not reopen when closed before the start reply arrives", async () => {
    let release: (r: Response) => void = () => {};
    const fetchImpl = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/auth/secure-code") return json({ body: SIGNED_OUT });
      return new Promise<Response>((resolve) => {
        release = resolve;
      });
    });
    render(
      <SecureCodeSignIn
        fetchImpl={fetchImpl as unknown as typeof fetch}
        mutatingHeaders={async () => ({})}
        now={() => NOW}
      />
    );
    fireEvent.click(await screen.findByRole("button", { name: "Sign in with secure code" }));
    await screen.findByRole("dialog");
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(fetchImpl).toHaveBeenCalledTimes(2));
    await act(async () => {
      release(json({ body: CODE_SHOWN }));
    });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("focuses the confirmation input once the code is shown", async () => {
    setup({
      "/api/auth/secure-code": [{ body: SIGNED_OUT }],
      "/api/auth/secure-code/start": [{ body: CODE_SHOWN }],
    });
    fireEvent.click(await screen.findByRole("button", { name: "Sign in with secure code" }));
    await screen.findByRole("dialog");
    await waitFor(() =>
      expect(document.activeElement).toBe(screen.getByLabelText("Confirmation code"))
    );
  });

  it("only links an https verification URL", async () => {
    setup({
      "/api/auth/secure-code": [{ body: SIGNED_OUT }],
      "/api/auth/secure-code/start": [
        { body: { ...CODE_SHOWN, verification_uri: "javascript:alert(1)" } },
      ],
    });
    fireEvent.click(await screen.findByRole("button", { name: "Sign in with secure code" }));
    const dialog = await screen.findByRole("dialog");
    expect(screen.queryByRole("link")).toBeNull();
    expect(dialog.textContent).toContain("javascript:alert(1)");
  });
});

describe("formatRenewsUntil", () => {
  it("says today, tomorrow, or the date", () => {
    const base = new Date(2026, 11, 18, 9, 0, 0);
    const at = (d: Date) => d.getTime() / 1000;
    expect(formatRenewsUntil(at(new Date(2026, 11, 18, 17, 30)), base)).toBe("17:30 today");
    expect(formatRenewsUntil(at(new Date(2026, 11, 19, 8, 5)), base)).toBe("08:05 tomorrow");
    expect(formatRenewsUntil(at(new Date(2026, 11, 21, 8, 5)), base)).toBe("08:05 on Dec 21");
  });
});
