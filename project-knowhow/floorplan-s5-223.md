# Floorplan S5: the Agent sheet (#223)

Spec §2.7, §6.8 and §7.2 (`AgentView`) of `docs/superpowers/specs/2026-12-20-partyfact-floorplan-design.md`.
Builds on `floorplan-s0-201.md` (api boundary, fakes), `floorplan-s4-212.md` (`revealHidden`,
`AgentText`, the slice-sheet cascade) and `skills-mcp-187.md` (what the skills routes enforce).

## Where things are
- `frontend/src/state/agentActions.ts`: `agentAct(api, csrf, action)`, the one place a sheet action
  becomes a write, and `checkShownBundle(addition)`. Every action is one call on the existing
  `api.skills` (`skillsClient`), `api.preferences` or `api.runs.setWorkerPaused`; there are no new
  routes. It never rejects; failures come back as plain words.
- `frontend/src/state/useAgentView.ts`: the `AgentView`, plus `act` (write, then re-read the agent
  view only), `turnOnFailed`, and `setPaused` for the Floor (Next line, palette), which also notifies.
- `frontend/src/floor/`: `AgentSheet` (composition, busy/errors per control, focus hand-off),
  `SkillList` (+ `SkillRack`, `SkillMark`), `SkillReview`, `AddSkill`, `SkillsLocation`, `WorkSwitch`,
  `LearnedList`, `ConfirmButton`, `agentSheetText.ts` (words, `revealFile`), `agent.styles.css`.
- The S0 `.fp-skill*` and `.fp-sheet-line` rules left `floor.css` with the S0 sheet.

## Binding an approval to what the review showed
- **The card hands back the very `SkillAdditionView` it rendered**, and `agentAct` builds the
  request from that object only. `skillsClient.decide` takes a `SkillAdditionRef`
  (`addition_id` plus `bundle_sha256`) and never sends an approve without the hash.
- **The browser re-hashes what it showed**, the way `SkillBundle.sha256` does: sha256 over every
  `path + NUL + sha256(bytes)` in path order, with SKILL.md from `skill_md` and the rest from
  `text_files`, encoded as UTF-8. A lossless round trip holds: the backend only stores valid
  UTF-8, and a leading BOM survives `TextEncoder`. Paths are ASCII (`check_path`), so JS `sort()`
  is Python's `sorted()`. A different hash sends nothing ("What's shown here isn't what you'd
  approve…").
- **Images are verified through `files[].sha256` since #236** (`floorplan-followups-236.md`); before that:
- **Images cannot be re-hashed.** `get_addition` lists them by name only. A bundle with an
  image is `unshown`: approval rests on the server's hash alone, and the card says "1 image isn't
  shown here. Approve only if you trust where this skill came from." A file that is neither shown
  nor an image (`.png .jpg .jpeg .gif`, the only non-text the validator allows) is a `mismatch`.
- **Approve waits until every text file was read to its end.** Opening a file is not reading
  it: a 512 KiB file can put its payload after thousands of blank lines below the 320 px box.
  A zero-height sentinel ends each `<pre>`, and an `IntersectionObserver` (root: the viewport, so
  both the file's own scroll box and the sheet's clip it) marks the file read the first time the
  sentinel comes into view; a check then draws in the file's ring. Each row shows lines · bytes
  (S4's `textSize`). Without `IntersectionObserver` (jsdom), opening counts, as before. The card is
  keyed by `addition_id:bundle_sha256`, so a changed bundle starts its review again.
- **Hidden characters.** `revealFile` splits on CRLF first, so Windows line ends are not chips
  but a lone CR is. Each line goes through S4's `revealHidden`, then through the skill-only set:
  - variation selectors U+FE00–FE0F and U+E0100–E01EF, except U+FE0E/FE0F right after a
    symbol, an emoji or a keycap base;
  - private use;
  - unassigned (`/\p{Cn}/u`, kept as a literal regex by the safari14 build).
  The card counts the chips. Since #233 the validator refuses every character this chips
  (`skills-asks-233.md`: `first_hidden`, parity measured), and text-checks every file that
  decodes as UTF-8, images included, so an accepted skill shows none.
- No Web Crypto means no approval here, in S4's words.

## The known gap, said plainly
**Closed by #264:** chat reads the built-ins from the app bundle, so the view says `on` and
`in_use` from the start (`builtin-skills-on-264.md`, with the copy below to drop).
`floorplan.agent` marks a built-in skill `in_use` only when the vendored publish is `published`.
Workers load built-ins regardless (`skills/archive.py`: the Databricks skills always, and the
Partner skills by track). The Built in group therefore always carries this note: "Runs get these
whether or not they're on: every run has the Databricks skills, and a run gets the Partner AI
Dev-Kit skills its track needs. On, the agent in chat can read them too." Turning them on is
explained as what it is: a publish to `<catalog>.<schema>` so the chat agent's Skills MCP can
read them. Statuses come from the view unchanged.

Other honest calls:
- A signed-out or uncatalogued sheet shows the Unity Catalog count as a dash, with "Sign in with a
  code to list your skills." or "Save the catalog to list your skills.", never "No skills yet.".
- Added skills are PartyFact's own rows, so their group is listed signed in or not.

## Reads commit in the order they started (`useView`)
- A write re-reads its view at once (`slice.load()`), but the pinned-tab poll may already be in
  flight. `useSession.poll` drops stale polls only when a full refresh bumped the generation, so
  the poll's older view landed after the re-read: a decided review came back, the pause switch
  flipped back for up to 15 s. `useView` now numbers each read when it starts and drops a commit
  older than the last one applied. It holds for every view hook, S3's Connections re-read too.

## Turning the built-in skills on
- `POST /api/skills/publish-vendored` returns 202 and runs as a background task. The view only
  reports `turning_on`, so the hook re-reads `/api/agent` every 2 s while it says so. With the
  in-memory `FakeUc`, the 57 skills are on within one or two reads.
- **Failure has no reason in the view.** A turn-on this tab started (or saw running) is watched;
  if it ends at `off`, `turnOnFailed` is set and the box says "Couldn't turn on built-in skills.
  Try again." The vendored detail stays server-side (see Backend asks).
- **Judge a turn-on only from its own re-read.** A poll from before the click also says "off".
  If it lands while the turn-on's re-read is still on its way, it looks like a failure. `act`
  arms the judgement only after its re-read has committed (a counter in the effect's deps).
- A publish that finishes before the first re-read never shows `turning_on`. The sheet still
  says "Built-in skills are on…" (it remembers the click), and moves focus to the line, because
  the box and its focused button leave with the state.
- The rack (one 3 px slot per skill, grouped by source) fills in a left-to-right sweep when many
  slots change in one read (`transition-delay: calc(var(--i) * 6ms)`). floor.css's reduced-motion
  rule zeroes durations but **not delays**, so the sheet zeroes the delay too, or the sweep would
  step.

## UI pitfalls found
- **The fp-class scan reads ids too.** `styles.test.ts` matches `\bfp-[a-z0-9-]+` in `.tsx`, so an
  id template like `` `fp-pref-${id}` `` counts as an unstyled class. Name ids `floor-*`.
- **A label that wraps its hint renames the field.** `<label>GitHub URL<input/><span>hint</span>`
  gives the accessible name "GitHub URL hint…", so `getByLabelText("GitHub URL")` picked the
  radio of the same name. Label only the name (`htmlFor`), and point `aria-describedby` at the hint.
- **jsdom's `File` has no `arrayBuffer()`.** `AddSkill` reads uploads with `FileReader`, which
  every browser and jsdom support.
- **Escape inside the sheet closes it.** The Overlay listens on `document`. `ConfirmButton` steps
  back from "Confirm remove" on Escape and calls `stopPropagation()` on the React event. React
  listens at the root, so the native event never reaches `document`.
- **Focus hand-off after a write.** The control that was clicked often leaves with the re-read
  (a decided review, a removed row, the catalog field when the disclosure folds after the first
  Save). Commits land a render later than the awaited write. `perform` records the focused
  element; a layout effect after the next render moves focus to the section's status line if that
  element is no longer connected, or sits in a closed `<details>`. A passed check focuses the new
  review's heading, so `AddSkill` must not refocus its opener on success (only on Cancel).
- The workstation's `input { min-width: 190px; flex: 1 1 200px }` and Lava focus ring apply here
  too. Inputs and the radio-backed segmented control are reset at (0,2,0) under
  `.fp-sheet-sections`. Button skins use the same scope (the cascade tie from S3/S4).
- The 36 x 20 switch is S0's. On phones its target grows to 44 px through an `::after` hit area,
  without redrawing it.

## Fakes
- `api/fake/agent.fake.ts` holds the sheet's state (`World.agent`: location, `builtinOnAt`, UC
  skills, additions with every file's text) and its routes. These are the legacy skills
  writes, `GET /api/skills` (now derived from the same state), and preferences activate/delete.
  The messages and gates mirror the backend, and signed-in comes from `world.secureCode`. Seeds:
  `signed_out` (firstRun, connecting), `connected`, `review` (needsApproval, multiRepo: built-ins
  off, a hostile two-file review) and `errors` (a failed added skill, a review with an image).
- `builtinSkills.fake.ts` lists the real 57 (id, frontmatter name, first sentence), generated
  once from `skills/databricks` and `skills/partner`.
- `sha256.fake.ts` is a synchronous SHA-256, because fake routes answer synchronously. The
  approve tests prove it agrees with `crypto.subtle`: the browser check passes only if it does.
- `connected()` copies `PREFERENCES`, because the activate route mutates rows in place and the
  constant is shared by every fake.

## Tests
- vitest, 22 new: `agentActions.test.ts` (5), `useAgentView.test.tsx` (3), `useView.test.tsx` (1),
  `SkillList.test.tsx` (1, plus 5 built-in states), `SkillReview.test.tsx` (2, with a jsdom
  `IntersectionObserver` stub that a test drives), `AddSkill.test.tsx` (2), `LearnedList.test.tsx`
  (1), `AgentSheet.test.tsx` (2, on the fake through `FloorShell`).
  Six mutants (no read gate, no mismatch refusal, no reveal, count shown when unread, one-step
  remove, failure never set) each failed their test.
- The CUJ is `test_floor_agent_sheet_in_real_chrome`. `_live_floor` takes `app_state`
  (set after `attach_to`); it injects `SkillsAccess(_Provider(True), …, FakeUc().transport())`.
  The CUJ saves the catalog, turns the built-ins on (57 finalized in the fake UC), uploads a
  hostile SKILL.md, sees it as text, approves it and checks the DB row's `bundle_sha256` equals
  `bundle_from_files(...).sha256`. It then pauses, and the switch stays on across a reload.
  The schema is `partyfact_owner_201`.

## Backend asks (not done here)
All done in #233 except `SkillView.status` from the agent's real skill set; see
`skills-asks-233.md` for the fields and the frontend follow-ups.
- `BuiltinSkills.failed_reason`: the vendored publish's failure (`skills_settings.vendored_detail`).
- `SkillsLocation.default_catalog`: the workspace default, to prefill the catalog (the legacy page
  has it).
- A Unity Catalog read failure on the view: `_published_skills` returns `[]` on any exception, so
  "none" and "couldn't read" look the same.
- `SkillFile.sha256` per file, so a bundle with images can be re-hashed in the browser too.
- The upload cap on the view (the sheet hardcodes `MAX_ARCHIVE_BYTES`, 700 KiB), and
  `pending_total` (the view lists at most 10 reviews and does not say there are more).
- `SkillView.status` from the agent's real skill set (spec §7.2 already lists this gap).
- `bundle.py`: refuse variation selectors (U+FE00–FE0F, U+E0100–E01EF) in added text, and run
  `_hidden` on an image-suffixed file that decodes as UTF-8 (or refuse it).
- `/api/agent` builds "Added by you" from `store.list_additions`, which returns the newest 50 rows
  of any status (`MAX_LISTED_ADDITIONS`). Workers get every published addition. After 50 attempts
  an older published skill drops out of "Added by you" while still in use, and shows under From
  Unity Catalog with no Remove.
- `PreferenceView` has no `pref_key`, but the agent is told `- [scope] pref_key: value`, and
  "Use this" replaces any active preference with the same key. A factory-scoped preference whose
  factory has no repo comes back `scope_repo: null`, which the contract defines as "all repos".
