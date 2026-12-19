# Workstation Re-skin, Part 2: the Live Event Display (#169)

Design spec `docs/superpowers/specs/2026-12-18-partyfact-home-launch-design.md` §3, §8.2, §14.
Builds on `event-display-148.md` (model, geometry, SVG), `event-display-webgl-151.md` (the
renderer switch) and `workstation-reskin-161.md` (pill encoding). Replaces the Factory Topology
strip.

## Pieces
- `frontend/src/eventAdapters/runsToEventModel.ts`: pure. `runsToEventModel(runs, factories)`
  takes the `/api/runs` entries (with their `results`) and the `/api/factories` entries and returns
  `{ model, rows, omitted }`. `rows` is the text list, one per drawn run, with each guardrail mark's
  key and words. `model.description` is the accessible name.
- `frontend/src/components/LiveEventStrip.tsx` mounts `EventDisplay` (WebGL where it can, SVG
  otherwise) beside the list. App.tsx passes `runs` and `factories` and the fold toggle. The fold
  is stored under `codaf-live-event` (palette: "Show / Hide Live Event").
- One table-driven test covers the mapping (`runsToEventModel.test.ts`); `LiveEventStrip.test.tsx`
  covers the name and the list; `App.test.tsx` covers mount and fold.

## Mapping (as built)
| Input | Drawn as |
|---|---|
| One run | one line; green Claude Code, blue Codex |
| `queued` `dispatched` `running` `publishing` | solid line, no block |
| `awaiting_input` | `state: "drafted"` (dashed, 55 %); the words say "Waiting for your answer" |
| `in_review` `done` | block on the outer ring |
| `failed` `needs_human` `paused_auth` | new `state: "stopped"`: an **amber** block where results would land (never red) |
| `hook_denials_total > 0` | one stop at ring 2 per run, the count in words |
| `judge_blocked_total > 0` | one stop at ring 3 per run |
| `judge_flags_total - judge_blocked_total > 0` | one judge flag at ring 3: amber **outline** bars |
| `cancelled` `closed_unmerged` | not part of the event |

- **Agent:** the run's factory `config.harness`. `codaf.runs.harness` exists but every insert
  leaves it at its default `'claude'`; the worker picks the agent from the factory config at
  dispatch (`SandboxDispatcher.__call__`). No backend change was needed. If a factory's harness is
  edited after a run, that run is drawn in the new colour.
- **Counts:** `results` is read through `parseRunResults`, so `judge_blocked_total` is already
  bounded by the listed flags (#156: `injection_blocked` counts as a block whatever `blocked`
  says). Anything that is not the API's shape draws no guardrail marks.
- **At most 8 runs** (`MAX_LIVE_RUNS`, newest first); the head and the name say "Showing the 8
  newest of N". All runs stay in Factories & Runs.
- **Headings:** FNV-1a of the run id, so a run never moves on a refresh. Runs are placed oldest
  first and a newer run steps on in 24° steps until it is 24° clear of every older one: a drawn run
  never moves when a newer one arrives, and 15 steps always fit 8 runs.
- **Branches** are nearly straight (curvature 900, bending back toward the run) and leave 10° /
  16° beside it, so each key lands within about 9° of its run. With Home's curvature (150–170)
  branches drifted about 30° and keys of neighbouring runs landed on each other.

## `EventModel` additions (backward compatible)
- `EventRun.state` gains `"stopped"`. `layoutEvent` gives such a run a `halt` placement (same as
  `result`); `EventDisplaySvg` draws it as `rect.pf-det-halt`.
- `EventModel.flags?: EventFlag[]` (`{ id, agent, heading, rho, key }`, always ring 3).
  `layoutEvent` returns `flags`; the SVG draws `g[data-kind="flag"]` with a `pf-det-flag-run`
  branch and two `rect.pf-det-flag` outlines (`vector-effect: non-scaling-stroke`, 1.5px).
- `EventModel.description?: string` overrides `describeEvent`. The live event needs it because
  `describeEvent` calls a dashed run "drafted, not yet approved".
- **`eventScene.ts` and `EventDisplay.tsx` are untouched** (#152 edits them). The scene draws a
  stopped run as a plain line and ignores flags. The halt block and the flag marks use classes that
  are not in home.css's `[data-renderer="webgl"]` transparent list, so the SVG keeps painting them
  over the canvas. They sit on the flat plane, a pixel or two off the helix at the rest tilt.
  Flag keys come after the stops in the DOM, because the scene moves `.pf-det-key` by index and has
  offsets only for stops.

## Tokens
- `.pf-tokens` is a token-only class: home.css's two token rules are `.pf-page, .pf-tokens` and
  the dark pair. It carries the `--pf-*` colours, type and space tokens and nothing else, so the
  detector, `EventDisplay`'s palette read and the list's swatches re-theme with the page.
  `homeStyles.test.ts` and `styles.test.ts` look the rules up by that exact selector list.
- In the strip the quadrant names are hidden (no track, and unreadable at 232px), ring numbers are
  set at 26 units and keys at 44 units, so they read at about 7px and 12px.

## Deleted
- `FactoryCanvas3D.tsx`, `factoryScene.ts`, `factoryTopology.ts` and their three test files; the
  `.codaf-fabric*` CSS and the `--fabric-wire` / `--fabric-grid` tokens.
- What only described that strip went with it: the Control Plane hub's worker detail and
  `data-flow` (the sidebar Worker pill still says ACTIVE / PAUSED / OFFLINE), and the Unity
  Gateway node's terminal readiness (the terminal bar's pill still says it). The tests asserting
  them were removed from `App.workerTruth`, `App.terminalTruth`, the main CUJ and the #126 CUJ.
- The page title is "PartyFact" (`index.html` and `APP_TITLE`).

## Verification recipe
- Throwaway matrix outside `tests/` that reuses the fixtures (see `workstation-reskin-161.md`):
  `PYTHONPATH=tests:backend CODAF_REQUIRE_CHROME=1 uv run --no-sync pytest -p conftest
  -o addopts="" <file> --rootdir=<its dir>`, seeding factories with `FactoryConfig(harness=…)`,
  runs by `INSERT INTO codaf.runs`, and `run_results` events (`source='run_folder'`). Wait for
  `.pf-det-box[data-renderer="webgl"]` before the shot; launch Chrome with
  `--enable-unsafe-swiftshader`.
- Bundle against 149d07b: main JS gzip 129.88 → 128.11 kB (−1.77), CSS 15.88 → 15.84 kB
  (−0.04). The lazy `factoryScene` chunk (3.09 kB) is gone and `three` shrank 138.39 → 136.43 kB;
  `eventScene` is unchanged at 3.79 kB.
