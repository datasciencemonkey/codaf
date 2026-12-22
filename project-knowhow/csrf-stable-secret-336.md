# A stable CSRF secret (#336, backend)

**Symptom (owner, live on dev, 2026-12-22).** In the Message-the-worker bubble, the first
message was delivered. The app was then redeployed, and the second message failed with "Not
sent: Missing or invalid X-CoDAF-CSRF token". The cause was `load_settings`, which took
`CODAF_CSRF_SECRET` or else `secrets.token_hex(32)` on every process start. Each restart
therefore invalidated the token (`HMAC(secret, "codaf-csrf:<owner>")`) that every open page got
from `/api/me`.

## The fix: derive it from the persisted credential key
- `cred_store.derive_csrf_secret(spec)` is HKDF-SHA256 over the **active** (first) key of the
  ring. It uses the keyring's salt and its own `info=b"codaf-csrf-secret-v1"`, the same way
  `derive_keyring` splits the AEAD and row-HMAC keys. It returns the result as hex.
- `bootstrap_runtime` applies it right after `resolve_cred_key` with
  `replace(settings, csrf_secret=…)`, unless `Settings.csrf_secret_from_env` is set
  (`CODAF_CSRF_SECRET` still wins). It then yields the result as `BootstrappedRuntime.settings`,
  and `serve_app` builds `DualListenerServer(settings=rt.settings)`.
- **Why this and not a new secret resource or a second app-scope key:**
  - A listing boots from `app.yaml` alone (#195): no DAB variable, and no required resource. A
    bound `codaf-csrf-secret` would be one more admin prerequisite that most installs never
    meet.
  - A second `partyfact-<app>` key would add more Secrets API reads, writes and failure modes on
    every boot.
  - The credential key is already persisted (env, bound resource or app scope), and
    `verify_key_checks` already locks the boot if it changes. So the derived secret is the same
    in every process of an install: a restart, a redeploy, and the roughly 2.5 min when the old
    and new process both serve (#267).
  - HKDF is one-way, so the CSRF secret (and the tokens the browser sees) reveal nothing about
    the AEAD or row-HMAC keys.
- **What still gets a per-process secret:**
  - Dev mode: its throwaway key is new on every start.
  - A locked boot (no key): only the claim screen serves.
  - No database.
  These three keep the old behaviour. The claim-scoped token (`issue_claim_csrf_token`) uses
  the same secret, so it now survives a restart too.
- **Rotation.** The secret follows the ring's *active* id. Putting a new key first changes the
  CSRF secret once, so each open page needs one re-fetch, which the frontend does on a CSRF 403
  (fe-#336).
- **Never logged.** `Settings.csrf_secret` stays `repr=False`, `BootstrappedRuntime` only shows
  `Settings`' repr, and no log line names the value. The restart test checks `caplog`.

## Tests
- `tests/test_runtime_boot.py::test_a_page_csrf_token_still_works_after_an_app_restart` boots
  `serve_app` from the app.yaml env twice on one `FakeSecrets` store (the app scope kept across
  boots) and one Lakebase. It reads `/api/me`'s token from boot 1 and sends it on a
  `PUT /api/agent/builtin-skills` to boot 2, which returns 200. Before the fix this was exactly
  the issue's 403 "Missing or invalid X-CoDAF-CSRF token".
- `test_codaf_csrf_secret_still_pins_the_csrf_secret`: `bootstrap_runtime` keeps the env value.
  It was mutation-checked by forcing the derive branch.
- **Pitfall:** tests that build `DualListenerServer(settings=settings)` themselves around
  `bootstrap_runtime` keep their own random secret, and they still compute the CSRF from
  `settings.csrf_secret`. Only `serve_app` (production) serves `rt.settings`.
