import type {
  CodeFlow,
  Result,
  SecureCodeClient,
  SecureCodeFailure,
  SecureCodeStatus,
} from "../secureCode";

/**
 * An in-memory stand-in for the #138 endpoints, for tests and nothing else.
 *
 * It behaves like the backend's two-code flow: `start` issues a code, `confirm` takes the
 * matching confirmation code, a wrong code uses one of three tries, the third ends the flow, and
 * sign-out returns to signed out. Set `startFailure` / `confirmFailure` / `signOutFailure` to answer with a fixed
 * backend error instead (device code not enabled, invalid device code, …). `hold()` keeps the
 * next call pending until `release()`, to see in-between states such as Starting.
 */
export interface FakeSecureCodeClient extends SecureCodeClient {
  session: SecureCodeStatus | null;
  owner: string | null;
  startFailure: SecureCodeFailure | null;
  confirmFailure: SecureCodeFailure | null;
  signOutFailure: SecureCodeFailure | null;
  readonly calls: string[];
  /** The confirmation code the fake IdP accepts for the current flow. */
  readonly confirmationCode: string;
  hold(): void;
  release(): void;
}

export const FAKE_FLOW: CodeFlow = {
  flowId: "flow-fake-0001",
  userCode: "WXYZ-1234",
  verificationUri: "https://ws.example.com/device/verification",
  triesLeft: 3,
  expiresIn: 600,
};

export const SIGNED_OUT: SecureCodeStatus = { state: "signed_out", renewsUntil: null, scopes: [] };

export function fakeFailure(code: string, message: string, extra: Partial<SecureCodeFailure> = {}): SecureCodeFailure {
  return { code, message, triesLeft: null, restart: false, ...extra };
}

export function createFakeSecureCodeClient(
  init: { session?: SecureCodeStatus | null; owner?: string | null; renewsUntil?: number } = {}
): FakeSecureCodeClient {
  let tries = 0;
  let gate: Promise<void> | null = null;
  let open: (() => void) | null = null;
  const renewsUntil = init.renewsUntil ?? Math.floor(Date.now() / 1000) + 24 * 3600;

  const fake: FakeSecureCodeClient = {
    session: init.session === undefined ? SIGNED_OUT : init.session,
    owner: init.owner === undefined ? "owner@partner.com" : init.owner,
    startFailure: null,
    confirmFailure: null,
    signOutFailure: null,
    calls: [],
    confirmationCode: "CONF0001",
    hold() {
      gate = new Promise((resolve) => (open = resolve));
    },
    release() {
      open?.();
      gate = null;
      open = null;
    },
    async status() {
      fake.calls.push("status");
      await gate;
      return fake.session;
    },
    async start(): Promise<Result<CodeFlow>> {
      fake.calls.push("start");
      await gate;
      if (fake.startFailure) return { ok: false, error: fake.startFailure };
      tries = FAKE_FLOW.triesLeft;
      return { ok: true, value: { ...FAKE_FLOW } };
    },
    async confirm(flowId, code): Promise<Result<SecureCodeStatus>> {
      fake.calls.push("confirm");
      await gate;
      if (fake.confirmFailure) return { ok: false, error: fake.confirmFailure };
      if (flowId !== FAKE_FLOW.flowId || tries <= 0) {
        return {
          ok: false,
          error: fakeFailure("unknown_flow", "This sign-in is no longer active. Start again.", { restart: true }),
        };
      }
      if (code.trim() !== fake.confirmationCode) {
        tries -= 1;
        return tries > 0
          ? {
              ok: false,
              error: fakeFailure(
                "invalid_confirmation_code",
                "That confirmation code didn't match. Check it and try again.",
                { triesLeft: tries }
              ),
            }
          : {
              ok: false,
              error: fakeFailure(
                "too_many_tries",
                "That confirmation code didn't match 3 times. Start again.",
                { triesLeft: 0, restart: true }
              ),
            };
      }
      tries = 0;
      fake.session = { state: "signed_in", renewsUntil, scopes: ["all-apis", "offline_access"] };
      return { ok: true, value: fake.session };
    },
    async signOut(): Promise<Result<SecureCodeStatus>> {
      fake.calls.push("signOut");
      await gate;
      if (fake.signOutFailure) return { ok: false, error: fake.signOutFailure };
      fake.session = SIGNED_OUT;
      return { ok: true, value: SIGNED_OUT };
    },
    async identity() {
      return fake.owner;
    },
  };
  return fake;
}
