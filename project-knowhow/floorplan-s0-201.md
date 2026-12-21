# Floorplan S0: the api boundary, state hooks, fakes and the `#floor` shell (#201)

The foundation the Floorplan slices (S1–S6) build on. Spec:
`docs/superpowers/specs/2026-12-20-partyfact-floorplan-design.md`. Contract: `floorplan-contract-198.md`.

## Layout of the code
- `frontend/src/api/`: the only HTTP in the app.
  - `http.ts` is the `Transport` seam (`fetch`, `openStream`) plus `Http` helpers (`get` with a 10 s timeout, `send` with the CSRF header, `read`/`write` returning `Read<T>`/`Reply<T>`).
  - Legacy resource modules (`session`, `runs`, `attention`, `connections`, `conversation`, `preferences`, `terminal`, `skills`, `secureCode`, `installStatus`) serve the old workstation and every write.
  - `views.ts` holds the six contract reads (`listRuns`, `getRun`, `listApprovals`, `getConnections`, `getAgent`, `getConversation`); they reject with one `ApiError` (`status`, `message`, `code`, `transient`).
  - `client.ts` (`PartyFactApi`, `createHttpApi`) and `context.tsx` (`ApiProvider`, `useApi`) wire it together.
  - `types.ts` is the one seam that UI code imports wire shapes from.
- **`frontend/src/api/schema.ts` is generated.** Run `npm run api:gen` (`frontend/scripts/api-gen.mjs`, openapi-typescript 7.13.0, dev-only) after a contract change. The file's header records the sha256 of the `shared/openapi.json` it came from, and `schema.test.ts` checks it two ways.
  - **Same contract.** The file must be exactly what the generator writes, so a hand edit or a stale file fails.
  - **The contract moved on.** Since #204 a `be-` PR may regenerate `shared/` additively without touching `frontend/**`, so the frozen types stay valid. The test then only checks that every view `views.ts` names still exists; a removed or renamed view fails. The next `fe-` PR regenerates to use what was added.
  - **Missing nullable keys.** For the same reason, the fake's runtime schema check (`fake/views.test.ts`) accepts a missing required key only when null is allowed for it. `satisfies` against the frozen types still catches omissions at compile time.
  - **Hashing.** It uses Web Crypto (`crypto.subtle`) because the frontend tsconfig has no `node:` types.
- `frontend/src/state/`: hooks.
  - The workstation's data moved out of `App.tsx` unchanged into `useSession`/`useLiveSync`, `useRuns`, `useAttention`, `useConnections`, `useAgentConversation`, `useSkills`, `usePreferences` and `useTerminal`.
  - The Floor's view hooks are `useView` plus `useRunsView`, `useApprovals`, `useConnectionsView`, `useAgentView` and `useConversationView`.
- `frontend/src/floor/`: the shell (`FloorRoot`, `FloorShell`, `TopBar`, `NextLine`, `Section`, `FloorRows`, `StateMark`, `Overlay`, `ConnectionsPopover`, `AgentSheet`). Supporting files: `floorRoute.ts` (the hash model and the legacy redirect map), `floorModel.ts`, `nextLine.ts`, `connectionsText.ts` and `floor.css`.
- `frontend/DESIGN.md` records the Floor's visual system. It lives in `frontend/` because an `fe-` branch may not write the repo root.

## The api boundary
- **Look the globals up at call time.** `liveTransport` calls `fetch(...)` and `new EventSource(...)` at call time, so a test's `vi.stubGlobal("fetch" | "EventSource")` still applies to every request. The existing App tests needed no change.
- **The bans are a source grep.** `api/boundary.test.ts` reads every `src/**/*.{ts,tsx}` through `import.meta.glob(..., { query: "?raw", eager: true })` and checks two patterns:
  - `(?<![\w.$])fetch\(|new EventSource\(` outside `src/api`. A bare `\bfetch\(` also matches `transport.fetch(`.
  - `["'\`]/api/` in `floor/` and `cell/`. A bare `/api/` matches import paths (`../api/...`) and doc comments too.
- **Glob keys are relative to the test file.** Files in the test's own folder come back as `./x.ts`, not `../api/x.ts`.
- **The WebSocket stays put.** The terminal's WebSocket is still in `TerminalView`: spec §3.4 says the terminal folder is not edited.

## Slices: how App's one refresh survived the split
- **Two-phase loads.** Each hook exposes a `LiveSlice`. `load()` resolves to a *commit* (`() => void`) and never rejects on a failed read. `useSession.refreshAll` awaits `/api/me` plus every bound slice, then runs all the commits in one tick. That keeps three behaviours of the old `refreshLiveState`:
  - a failed `/api/me` sets `loadState = "error"` and applies nothing;
  - the whole refresh renders once;
  - **commit order is precedence**: the worker status (in `useRuns`) is applied after the attention list's `worker_paused`.
- **The 15 s poll.** `poll()` rethrows a network error or a 5xx (`failOn5xx`), so `useLiveRefresh` backs off and shows "Reconnecting…". A refresh generation counter drops a poll that started before a full refresh.
- **Binding.** `useLiveSync(session, slices)` binds the slices in a layout effect, so they are bound before the mount refresh runs in its effect. A hook whose slice is not bound fetches nothing, but its write actions still work. A Floor slice can therefore call `useRuns(session).cancel` without the legacy reads.
- **`createFactory`** returns `true` and leaves the refresh to its caller. The caller must close and clear the form first: a CUJ-style test asserts the form is gone right after the new factory row appears.
- **Seed state during render.** `SkillsView`'s catalog prefill is set during render, not in an effect. Otherwise the field renders empty once and a test reading `input.value` right after `findByLabelText` fails.

## Fakes (`frontend/src/api/fake/`)
- **The real client on a fake backend.** `createFakeApi(scenario, { now })` runs the real client on an in-memory `Transport`. One seeded `World` answers both the legacy routes and the six views (`fake/views.fake.ts`), so a write made through a legacy route shows up in the next view read.
- **Deterministic.** The world moves only on `advance(ms)` (run scripts step, streams emit, a PR lands) or on a write. Writes check `X-CoDAF-CSRF`.
- **Streams.** A `FakeEventSource` flushes its backlog in a microtask, after the caller has attached its listeners. Turn replies stream two `a2ui` frames and then `end`.
- **The scenarios.** There are seven: `firstRun`, `connecting`, `runsInFlight`, `needsApproval`, `prShipped`, `errors` and `multiRepo`.
  - `errors` fails `GET /api/floor` and `/api/runs` (503), `POST /api/a2ui/turn` (502), the proposal approve (409) and the built-in publish (403), and it drops every stream.
  - A command's `command_sha256` in the fake is the real sha256, so the browser re-hash check passes.
- **The schema check.** `fake/views.test.ts` validates every scenario's six views against `shared/openapi.json`, before and after `advance(30_000)`. It uses a 40-line checker for the keywords the views use (`$ref`, `anyOf`, `enum`, `type`, `required`, `additionalProperties: false`, `items`); there is no ajv dependency. A mutation check (a boolean set to `"yes"`) failed it as expected.
- **Name every fake module `*.fake.ts`.** The git-tree Marketplace audit (`audit_marketplace_build.py --git-ref HEAD`) treats a frontend file as a test double only by `.test.`/`.fake.` in its name. A fake that drops the suffix becomes a "runtime file", and the `all-apis` scope string in the secure-code fake fails the audit. `fake/index.ts` is the thin entry and holds no such strings.
- **Development only.** `FloorRoot` reaches the fake only through `import.meta.env.DEV` and a dynamic `import("../api/fake")`. Rollup drops the branch from a production build: grep `dist/assets` for `runsInFlight`, or rely on the CUJ, which opens `#floor?fake=runsInFlight` on the production build and asserts the live API. `npm run dev:fake` (`vite --mode fake`) opens `#floor` on `runsInFlight` when the hash names no scenario.

## Routing
- **The `floor` route.** `resolvePageRoute` gains `"floor"` for `#floor`, `#floor/…` and `#floor?…` (and not `#flooring`). `Root` mounts `FloorRoot` with `React.lazy`, so the entry chunk stayed at about 444 kB; the Floor is about 24 kB of JS plus 16 kB of CSS.
- **Floor paths.** `floorRoute.ts` covers `/run/<id>`, `/connections`, `/agent` and the query keys `repo`, `group` and `fake`.
- **Legacy hashes.** `LEGACY_FLOOR_REDIRECTS` holds the spec §2.1 table, keyed by the old hash name. It applies only under `#floor/<old>` until S9, so `#settings` still opens the workstation. `useFloorRoute` replaces a legacy or unknown path in place, and keeps the grouping in `localStorage["pf-floor-group"]`.
- **Navigation.** In jsdom (and in browsers), setting `location.hash` fires `hashchange` asynchronously. `navigate()` therefore uses `history.pushState` and dispatches one `HashChangeEvent` itself. Back still closes an overlay.

## Styling pitfalls
- **Vitest reads empty CSS by default.** `vite.config.ts` `test.css.include` must list a sheet (`/floor\.css/` was added) before `?raw` returns real text.
- **The workstation's global `button` skin.** It reaches up to (0,5,1) and includes `button[aria-pressed="true"]` (a Lava fill). The Floor resets it under `.fp-shell :where(button)` and skins controls through `--fp-btn-*` variables, as Home does with `--pf-btn-*`. The `CommandPalette` renders *outside* `.fp-shell`, so it keeps its own styles.
- **A focus ring round the whole dialog.** A dialog panel focused programmatically after a page load counts as `:focus-visible`. `.fp-overlay-panel:focus-visible { outline: none }` removes the ring; the panel is not a control.
- **The resting "waiting" mark is drawn in ink.** Lava is the fill of the single next action only. `--turn` is reserved for the moment a run turns to the owner (S4/S7). Spec §1 and §2.3 still say "Lava ring": that follows the owner's "Lava only on the one next action" brief and is flagged for the owner.

## Verifying
- **Screenshot harness.** Run `npm run dev:fake -- --port 5199`. Capture with Playwright (Python, `.venv`) on `/usr/bin/google-chrome`: add an init script that sets `localStorage['codaf-theme']`, open `/#floor[/path]?fake=<scenario>`, and wait until the Next line no longer reads "Checking…".
- **Dev-only console noise.** The Vite dev server has no favicon, so the first Chrome page logs one 404. The production CUJ (`tests/test_e2e_floor_cuj.py`) asserts zero console errors, zero CSP violations and no foreign requests.
- **Counting tests across worktrees.** A worktree with a *symlinked* `node_modules` fails to collect `home/fonts.test.ts` (the `@fontsource` `?raw` imports), so its count reads 4 low.
