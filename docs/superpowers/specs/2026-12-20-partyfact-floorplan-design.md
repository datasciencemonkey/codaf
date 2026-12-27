# PartyFact "Floorplan" UI design

- **Date:** 2026-12-21
- **Status:** built through S9 (#249, 2026-12-21): the Floor is the app's one screen. Where S9 differs from §3.2 and §7.5 (the detector's `--pf-*` set stays on `.pf-tokens`; the terminal CUJs are `xfail(run=False)`), see `project-knowhow/floorplan-s9-249.md`
- **Repo path once committed:** `docs/superpowers/specs/2026-12-20-partyfact-floorplan-design.md`
- **Scope:** the whole frontend in `frontend/src`. This is a design spec, not an implementation.
- **Supersedes:** the Home and Launch routes of `docs/superpowers/specs/2026-12-18-partyfact-home-launch-design.md`, and the "existing workstation views" list in `PRODUCT.md`. Both are updated in slice S9.

## 0. Read this first

**Not visually proven.** No prototype was built. This spec rests on reading the code, the owner's screen recording (`/tmp/rec-frames/`) and the Home/Launch reference shots. Slice S0 therefore ends with a screenshot gate: real Chrome, 1440×900 and 390×844, light and dark, before any other slice starts.

**The brief, in the owner's words (essence).**

1. Maximally reduce clutter; Apple-level minimalism; clear affordances.
2. GitHub sign-in sits beside the Databricks sign-in.
3. One long-running agent conversation, in a side panel that stretches on demand.
4. Skills live in a small agent settings pop-up that lists everything the agent has.
5. Factories are dropped. Repos come from chat; intent belongs to each run.
6. Each run shows its Sandbox link and its Omni session link.
7. The runs are the history.
8. Ultra-cool, futuristic, postmodern, minimal; GSAP, SVG and three.js; Databricks themes.
9. North star: it should feel like playing a game and running a factory, and a partner engineer should understand it in seconds with no docs.

**Owner decisions folded in after the first draft.**

| # | Decision | Where it lands |
|---|---|---|
| D1 | Group by repo: one lane per repo with its own counts, plus repo filter chips | §2.3, §3, §7 (S1) |
| D2 | The Browser Terminal is hidden, not deleted | §2.1, §3, §5.4, §7 (S9) |
| D3 | Agent Bricks is the only main agent; one conversation per owner | §2.5, §7.2 |
| D4 | Every run goes to a Sandbox; there is no in-app target | §2.3, §6, §7.2 |
| D5 | Built-in skills are turned on with one click; never auto-published | §2.7, §7.2 |
| D6 | Approve and Deny in the agent panel are native buttons calling REST routes, never A2UI actions | §2.8, §3 |
| D7 | Main stays shippable: the new UI is built at `#floor` beside the old workstation; S9 flips the default | §2.1, §7 |
| D8 | Contract first: the FE reads the API only through `frontend/src/api/` and builds against fakes | §7.1, §7.2 |

**Hard constraints (unchanged).**

- Databricks App behind the Apps proxy; strict CSP; no CDN fonts or scripts; everything bundled.
- 4.5:1 text contrast, full keyboard use, a `prefers-reduced-motion` equivalent for every animation.
- Motion never hides state and never blocks input.
- three.js is lazy-loaded, falls back to SVG, pauses off-screen and on a hidden tab, and draws nothing when idle.
- Animation reflects real state only.
- Light and dark are both first class. Desktop and phone both work.

---

## 1. Direction: Floorplan

PartyFact becomes one drawing: a plan view of a factory floor, with the owner as its operator.

**The loop, as a game.**

| Game role | Real thing |
|---|---|
| Operator | The owner |
| Foreman | The main agent (Agent Bricks), in the side panel |
| Bay (a machine on the floor) | One run: a Sandbox with a live Omni session |
| Lane | One repo's bays |
| Your turn | An approval, a question or a flag that needs the owner |
| Output off the line | A pull request plus its evidence pack |
| Ledger | The Shipped list, which is the history |

**Why it is minimal.** One screen. Rows separated by hairlines, not cards. Lava appears in exactly two roles: the single next action, and "your turn". Auth status appears once.

**Why it is postmodern.** The machinery is the ornament. The only decoration is a registration dot grid, mono bay numbers, raw run ids and one oversized element per screen. The layout is deliberately asymmetric: a fixed 720 px working column, and an agent slab that grows over it. The game metaphor is **structural, never lexical**: no string in the UI says "foreman", "floor", "bay" or "factory". Labels are plain: "Runs", "Needs you", "Working", "Shipped", "Agent".

**Why it is futuristic.** The focused run opens as a live WebGL **Cell**: the existing detector, seen end-on, redrawn for one run and driven by that run's real events.

**How it stays Databricks.** Oat `#F9F7F4`, Navy `#0B2026` and Lava `#FF3621` are unchanged. DM Sans and DM Mono stay. The detector encoding from Home stays: green for Claude Code, blue for Codex, amber for a stop, a solid block for landed results.

### 1.1 Mechanics borrowed

| Mechanic | How it appears | Real state behind it |
|---|---|---|
| Tutorial level | First run shows five ghost stations that fill one by one | Connections, first turn, first run, first PR |
| One objective line | A persistent "Next" line with one action | Derived from connections, approvals and runs (§2.4) |
| Station progress | Five stations per run | `RunView.state` and `RunView.stage` |
| Interrupt / your turn | The bay turns Lava and a card rises to the top | A pending `ApprovalView` |
| Hold to confirm | Only for allowing a blocked command | The one decision that lets a guarded command through |
| Camera focus on a unit | Opening a bay dollies the Cell in | `#floor/run/<id>` |
| Collect | Output lands in Shipped; the counter ticks | A real `pr.url` |
| Lanes | Group by repo | `RunView.repo` |

### 1.2 Mechanics rejected as gimmicks

- XP, levels, streaks, badges, leaderboards, achievement toasts: progress not tied to real state.
- Confetti, particle bursts, screen shake.
- A mascot or avatar for the agent.
- Isometric conveyor-belt art, gears, skeuomorphic machines: illustration that is not data. (One exception, by the owner's decision, #293: a working run's status glyph is a small conveyor, drawn flat in the plan's hairlines. It is data: it is there only while the run is working or publishing, and its work piece stands at the run's station; §4.2 #29.)
- Sound: none by choice. The CSP allows media only from the app itself (`media-src 'self'`, #375).
- Ambient idle loops, breathing glows, shimmer skeletons. (The conveyor's belt, #293, loops only while its run works: never idle.)
- Countdown pressure, other than the real 24-hour sign-in expiry and real elapsed time.
- Kanban drag-and-drop: the owner cannot move a run between states, so dragging would lie. (One exception, by the owner's decision: the owner may drag the agent panel, its pill anywhere in the window (#265) and, open, sideways by its header (#291). It moves a window, never a run or its state; §2.5.)
- Rarity colours on output: an evidence pack is PASS, WARN or FAIL and nothing else.

---

## 2. Information architecture

One route. Everything else is a popover, a sheet or a panel over it.

### 2.1 Routes

**During the build (S0 to S8).** The old workstation, Home and Launch are untouched. The new UI lives at a preview route.

| Hash | Opens |
|---|---|
| `#floor` | The Floor |
| `#floor/run/<run_id>` | The Floor with that bay focused |
| `#floor/connections` | The Floor with the Connections popover open |
| `#floor/agent` | The Floor with the Agent sheet open |
| `#floor?repo=<owner>/<repo>&group=status\|repo` | Filter and grouping (combinable with the paths above) |
| `#floor?fake=<scenario>` | Development builds only: runs on the in-memory fake (§7.1) |

`routes.ts` gains a fourth `PageRoute`, `"floor"`, matched when the normalised hash is `floor` or starts with `floor/` or `floor?`. `Root.tsx` mounts `FloorShell` for it. Nothing else in `routes.ts` changes before S9.

**After S9 (the flip).** The bare URL opens the Floor. `#floor` stays as an alias. Legacy hashes redirect:

| Old hash | New destination |
|---|---|
| bare URL, Home section anchors, `#launch` | `#floor` (`#home` since #301) |
| `#workspace` | `#floor`, agent panel docked |
| `#attention`, `#factories` | `#floor` |
| `#settings` | `#floor/connections` |
| `#skills`, `#settings/preferences` | `#floor/agent` |
| `#terminal` | `#floor` (the terminal is unrouted; its code is kept) |
| any unknown hash | `#floor` (`#home` since #301) |

**Home is the default (#301).** The owner flipped it: the bare URL opens `#home`, and so does every bare hash in the table that went to the default (the old Home's anchors, `#launch`, an unknown hash). Under `#floor` nothing changed: `#floor/launch` or `#floor/<unknown>` still opens the Floor, and the other rows keep their destinations. While the first-run walkthrough's stage is up, Home's one Lava reads "Start the walkthrough" and opens the Floor, where the stage is.

**Home (#271, after S9).** `#home` opens a Home page again, now in front of the Floor rather than a long scroll: the brand in the top bar links it and ⌘K has "Home". It shows the Floor's own Next line, counts and sign-ins on an interactive grid, with "Open the Floor" as its one Lava action and "Tell the agent what to validate" opening the composer. `#home/<overlay>` opens Connections, Agent or Guardrails over it; a run is only ever focused on the Floor. The bare URL opens Home since #301 (above). See `frontend/DESIGN.md` (Home) and `project-knowhow/home-271.md`.

### 2.2 Home and Launch: merge, then drop the routes

Every visitor is already the authenticated owner, so a marketing page inside the install is clutter.

- **Launch** becomes the Floor's first-run state (§2.9): its request field is the composer, its sign-in step is the Connect station.
- **Home's long scroll** is dropped. Two parts survive because `PRODUCT.md` requires that honesty to stay reachable: "Five layers between an agent and your workspace" and "What these layers do not catch" move into a **Guardrails sheet**, opened from any run's guardrail counts and from ⌘K.
- "Before you start" (workspace prerequisites) moves to `docs/INSTALL.md` and to the Connections popover's error text when a prerequisite is missing.

### 2.3 The Runs surface (the Floor)

**Sections, in "what do I do next" order.**

1. **Needs you.** Hidden when empty. Approval cards, questions, flags, and runs that stopped and can be retried.
2. **Working.** Runs that are queued, starting, working or publishing.
3. **Shipped.** Runs with a pull request. This is the history. The count never includes a failure.
4. **Stopped.** A collapsed disclosure at the bottom, hidden when empty: failed runs the owner dismissed, cancelled runs, and pull requests closed without merging.

**A run row (a bay) shows, in this order.**

- Bay number: `RunView.seq`, two or more digits, DM Mono.
- State mark: a shape plus a word. Colour is never the only signal.
- Repo (omitted inside a repo lane) and intent.
- Last activity, as relative time.
- The station track: Queued → Sandbox → Working → Publishing → Shipped.
- Two links: **Sandbox ↗** and **Omni session ↗**. Each is plain text ("Sandbox starting…") until its URL is real, and plain text again ("Sandbox deleted 14:02") once it is gone.
- One secondary action: Cancel while working, Retry when stopped.

There is no target pill and no attempt pill. Every run goes to a Sandbox (D4). The attempt number shows only when it is 2 or more ("2nd try").

**State marks.**

| Mark | Word | States |
|---|---|---|
| ○ | Queued | `queued` |
| ◔ | Starting | `dispatched` |
| ◉ | Working | `running` |
| ◕ | Publishing | `publishing` |
| ◎ (Lava ring) | Waiting for you | `awaiting_input`, `needs_human`, `paused_auth` |
| ■ | Shipped | `in_review`, `done` |
| ▮ (amber) | Stopped | `failed` |
| ▫ | Cancelled / Closed | `cancelled`, `closed_unmerged` |

**Sketch A. Desktop, ≥1180 px, grouped by status (the default).**

```
┌──────────────────────────────────────────────────────────────────────────────────┐
│ ◎ PartyFact        ● Databricks ── ● GitHub ▾             ⌘K    ◐     Agent ⚙    │ 56
├────────────────────────────────────────────────────┬─────────────────────────────┤
│ NEXT  2 runs are waiting for you        [ Review ] │ Agent                 ⤢  ✕  │
│                                                    │                             │
│ (All 3) (acme/conn 1•) (acme/mcp 1•) (acme/share 1)│ you                         │
│                              Group  [Status] Repo  │ validate acme/conn:         │
│                                                    │ check the User-Agent        │
│ NEEDS YOU ───────────────────────────────────── 2  │                             │
│ 05 ◎ acme/conn   Allow this command?               │ ◎ I'd start one run in a    │
│      $ git push --force origin main                │   Sandbox for acme/conn.    │
│      Agent-written text      [Deny] (Hold to allow)│ ┌─────────────────────────┐ │
│ 06 ◎ acme/mcp    The agent asks:                   │ │ Approve this run?       │ │
│      "Which OAuth scope should the test use?"      │ │ acme/conn · User-Agent  │ │
│      [ Type your answer…                 ] [Send]  │ │ [Deny]    [Approve run] │ │
│                                                    │ └─────────────────────────┘ │
│ WORKING ─────────────────────────────────────── 3  │                             │
│ 05 ◎ acme/conn   check the User-Agent      4s ago  │                             │
│      ●━━●━━◉┄┄○┄┄○   Waiting for you               │                             │
│      Sandbox ↗    Omni session ↗          Cancel   │                             │
│ 06 ◎ acme/mcp    OAuth instead of PATs     1m ago  │                             │
│      ●━━●━━◉┄┄○┄┄○   Waiting for you               │                             │
│      Sandbox ↗    Omni session ↗          Cancel   │                             │
│ 07 ○ acme/share  validate the share        queued  │                             │
│      ◉┄┄○┄┄○┄┄○┄┄○   Queued · 1st in line          │                             │
│      Sandbox not started yet               Cancel  │                             │
│                                                    │                             │
│ SHIPPED ────────────────────────────────────── 12  │ ┌─────────────────────────┐ │
│ 04 ■ acme/conn   PR #41 ↗   Evidence ↓   PASS  2h  │ │ Tell the agent what to  │ │
│ 03 ■ acme/mcp    PR #12 ↗   Evidence ↓   WARN  1d  │ │ validate…             ➤ │ │
│ Show all 12                                        │ └─────────────────────────┘ │
│ ▸ Stopped 2                                        │                             │
└────────────────────────────────────────────────────┴─────────────────────────────┘
  Floor: fixed 720 px column                           Agent: 400 dock │ 760 wide │ full
```

**Grouping and filtering by repo (D1).** People start many runs at once and watch everything on one repo.

- The **repo bar** (filter chips plus the Group control) appears only when the loaded runs span two or more repos. With one repo it is absent.
- **Chips.** "All" plus one chip per repo. Each chip shows the repo and its count of unfinished runs. A Lava dot means that repo needs the owner. Chips sort by needs-you count, then working count, then latest activity. After five chips the rest fold into a "+N more" menu; ⌘K also offers "Show runs for <repo>".
- **Group control.** A two-option radio group: Status (default) or Repo. The choice persists in `localStorage["pf-floor-group"]` and in the hash.
- **Grouped by repo.** One **lane** per repo, in chip order. The lane header shows the repo (a link to GitHub) and its own counts: `needs you 1 · working 2 · shipped 9`. Inside a lane the order is Needs you, Working, Shipped (the two newest, then "Show all 9"), Stopped. Rows inside a lane drop the repo name, so the intent gets the room. A lane with nothing in Needs you and nothing in Working starts collapsed to its header.
- **The Next line is always global.** A filter never hides the fact that something needs the owner. If the filter hides it, the Next line's button clears the filter and jumps to the item.

**Sketch B. Desktop, grouped by repo (Floor column only).**

```
│ NEXT  2 runs are waiting for you                        [ Review ] │
│                                                                    │
│ (All 3) (acme/conn 1•) (acme/mcp 1•) (acme/share 1)                │
│                                          Group   Status  [Repo]    │
│                                                                    │
│ ▾ acme/conn ↗ ─────────── needs you 1 · working 1 · shipped 9      │
│   05 ◎ Allow this command?                                         │
│        $ git push --force origin main                              │
│        Agent-written text              [Deny]  (Hold to allow)     │
│   05 ◎ check the User-Agent                             4s ago     │
│        ●━━●━━◉┄┄○┄┄○   Waiting for you                             │
│        Sandbox ↗    Omni session ↗                     Cancel      │
│   04 ■ PR #41 ↗     Evidence ↓     PASS                     2h     │
│   02 ■ PR #38 ↗     Evidence ↓     PASS                     2d     │
│   Show all 9                                                       │
│                                                                    │
│ ▾ acme/mcp ↗ ──────────── needs you 1 · working 1 · shipped 3      │
│   06 ◎ The agent asks: "Which OAuth scope should the test use?"    │
│        [ Type your answer…                           ] [Send]      │
│   06 ◎ OAuth instead of PATs                            1m ago     │
│        ●━━●━━◉┄┄○┄┄○   Waiting for you                             │
│        Sandbox ↗    Omni session ↗                     Cancel      │
│   03 ■ PR #12 ↗     Evidence ↓     WARN                     1d     │
│                                                                    │
│ ▾ acme/share ↗ ────────── needs you 0 · working 1 · shipped 0      │
│   07 ○ validate the share                               queued     │
│        ◉┄┄○┄┄○┄┄○┄┄○   Queued · 1st in line                        │
│                                                                    │
```

**Sketch C. A focused bay** (click or Enter on a Working row; `#floor/run/<id>`). The row expands in place. Escape closes it.

```
│ 05  acme/conn · check the User-Agent                     Working · 2m │
│     CONNECTED ISV · CLAUDE CODE · run_8f3a2c                          │
│ ┌────────────────┐                                                    │
│ │                │  ●━━━━●━━━━◉┄┄┄┄○┄┄┄┄○                             │
│ │    the Cell    │  Queued  Sandbox  Working  Publishing  Shipped     │
│ │  (WebGL / SVG) │                                                    │
│ │    240 × 240   │  ACTIVITY                                  ● Live  │
│ │                │  14:02:11  tool_call    $ pytest -q                │
│ └────────────────┘  14:02:14  tool_output  12 passed                  │
│                     14:02:20  tool_call    $ git diff --stat          │
│                                                                       │
│  Guardrails: 1 command blocked · 0 flagged   What these catch ▸       │
│  Sandbox pf-run-05 ↗      Omni session ↗      Trace ↗        Cancel   │
```

A focused **Shipped** row shows the same header, the finished Cell (static picture), the `RunResults` block (outcome, evidence files, PASS/WARN/FAIL counts, guardrail detail) and the activity log.

**Sketch D. Phone, 390 px.** The Floor is the page; the agent is a bottom sheet.

```
┌────────────────────────────┐
│ ◎ PartyFact     ●─●    ⚙   │
│ NEXT 2 waiting   [Review]  │
│ (All 3)(acme/conn 1•)(ac… ⇄│   chips scroll; ⇄ = group toggle
│ NEEDS YOU               2  │
│ 05 ◎ Allow this command?   │
│    $ git push --force…     │
│    [Deny]  (Hold to allow) │
│ WORKING                 3  │
│ 05 ◎ acme/conn        4s   │
│    check the User-Agent    │
│    ●━●━◉┄○┄○  Waiting      │
│    Sandbox ↗   Omni ↗      │
│ SHIPPED                12  │
│ 04 ■ PR #41 ↗  PASS   2h   │
├────────────────────────────┤
│ ▔▔  Tell the agent…     ➤  │   bottom sheet: bar → half → full
└────────────────────────────┘
```

On a phone a focused bay is a full-screen sheet; the Cell is the SVG picture at 200 px.

### 2.4 The Next line

One line, always present at the top of the Floor, `aria-live="polite"`. It names the single next thing and carries at most one button. It is derived, never stored. First match wins:

| # | Condition | Text | Button |
|---|---|---|---|
| 1 | The API cannot be reached | Can't reach PartyFact. | Try again |
| 2 | Background sign-in expired | Sign in again to keep runs going. | Sign in |
| 3 | N pending approvals or stopped runs | N runs are waiting for you. (1: "1 run is waiting for you.") | Review |
| 4 | GitHub is not connected | Connect GitHub so runs can open pull requests. | Connect |
| 5 | Background sign-in never done | Sign in with a code so runs keep going for 24 hours. | Sign in |
| 6 | New runs are paused and runs are queued | New runs are paused. | Resume |
| 7 | The worker is offline | Runs aren't being picked up right now. Last seen 4m ago. | none |
| 8 | N runs working | N runs working. Nothing needed from you. | none |
| 9 | Nothing running, something shipped | Tell the agent what to validate next. | (focuses the composer) |
| 10 | First run | The current tutorial step (§2.9). | that step's action |

### 2.5 The agent panel

One conversation per owner with the one main agent, Agent Bricks (D3). There are no threads, no mode toggle, no History rail and no factory picker. The agent decides whether a message is a data question or a piece of work.

**Sizes.**

| Size | Width | Behaviour |
|---|---|---|
| Pill | 360 px, floating bottom right | The composer plus a one-line preview of the last reply. Typing or ⌘J opens the dock. It rests in the window's own bottom-right corner, and the owner may move it (#265): drag its frame (never the field) or use its grip's arrow keys; it stays inside the window, is remembered per browser, and a double-click on its frame or "Reset position" puts it back. On a phone it stays along the bottom. |
| Dock | 400 px | Sits at the window's right edge (#291; it was the Floor's right gutter). The Floor column is fixed at 720 px, so docking never reflows it. Below 1180 px the dock overlays the Floor. At Dock and Wide the owner may drag the panel sideways by its header; a double-click on the header or "Reset position" puts it back. |
| Wide | `min(760px, 60vw)` | Overlays the Floor with glass. The Floor dims and becomes inert. |
| Full | The viewport minus an 88 px rail | The rail shows one state mark per active bay, so the owner never loses sight of the line. |

**Stretch on demand.**

- The panel widens to Wide when the newest agent turn holds a `Table` with more than three columns, a `DiffPreview`, or a `CodeBlock` whose content overflows the dock width. `A2UISurface` reports this as `preferredWidth`.
- It never narrows on its own while the owner is reading. It returns to Dock only when the owner sends the next message and the reply is narrow.
- A manual resize (drag the left edge, the ⤢ button, or ⌘.) switches automatic stretching off until the panel is closed.
- Focus never moves because of a stretch.

**While a turn is in flight.** A mono elapsed timer and a plain label: the agent's own step label when the server sends one, otherwise "Thinking". No shimmer.

**History.** The conversation loads the newest turns and fetches older ones when the owner scrolls up. Past work is found in Shipped, not here.

**Sketch E. Agent panel sizes.** (Since #291 the header's ⤢ / ⤡ / ✕ are one Dock / Wide / Full control, with the current size pressed, and a Collapse to the composer button.)

```
 PILL                         DOCK (400)             WIDE (760, glass over Floor)
                              ┌──────────────────┐   ┌──────────────────────────────────┐
                              │ Agent      ⤢  ✕  │   │ Agent                     ⤡  ✕   │
                              │                  │   │                                  │
                              │ you  validate…   │   │ ◎ Here are next week's meetings. │
                              │ ◎ I'd start one… │   │ ┌──────────┬────────────┬──────┐ │
 ┌──────────────────────────┐ │   [Approve run]  │   │ │ Time     │ Meeting    │ RSVP │ │
 │ ◎ I'd start one run in…  │ │                  │   │ ├──────────┼────────────┼──────┤ │
 │ Tell the agent…        ➤ │ │ ┌──────────────┐ │   │ │ 11:00    │ AI EPL …   │ Yes  │ │
 └──────────────────────────┘ │ │ Tell the…  ➤ │ │   │ └──────────┴────────────┴──────┘ │
                              │ └──────────────┘ │   │ ┌──────────────────────────────┐ │
                              └──────────────────┘   │ │ Tell the agent…            ➤ │ │
                                                     │ └──────────────────────────────┘ │
                                                     └──────────────────────────────────┘
 FULL: ┌────┬──────────────────────────────────────────────────────────────────────────┐
       │ 05◎│ Agent                                                             ⤡  ✕   │
       │ 06◎│ …                                                                        │
       │ 07○│                                                                          │
       └────┴──────────────────────────────────────────────────────────────────────────┘
```

### 2.6 The Connections popover

One control in the top bar holds both sign-ins. It is the **only** place auth status appears. Collapsed, it reads as two dots joined by a hairline, with a word only when something is needed ("Sign in again", "Connect GitHub").

Both sign-ins are device-code flows, so both columns are the same `DeviceCodeCard`.

**Sketch F. Connections popover, desktop (520 px) and phone (full-screen sheet, stacked).**

```
┌ Connections ─────────────────────────────────────────────┐   ┌ Connections ────── ✕ ┐
│ DATABRICKS                   │ GITHUB                    │   │ DATABRICKS           │
│ ● Signed in as               │ ○ Not connected           │   │ ● you@partner.com    │
│   you@partner.com            │                           │   │ Runs keep going      │
│                              │ Needed so runs can open   │   │ until 18:03 tomorrow │
│ Runs keep going until        │ pull requests.            │   │ [ Sign in again ]    │
│ 18:03 tomorrow.              │                           │   │──────────────────────│
│                              │ [ Connect GitHub ]        │   │ GITHUB               │
│ [ Sign in again ]  Sign out  │                           │   │ ○ Not connected      │
│                              │                           │   │ [ Connect GitHub ]   │
└──────────────────────────────┴───────────────────────────┘   └──────────────────────┘

 A flow in progress (either column):
 │ 1  Copy this code          C461-CF3C   [Copy]           │
 │ 2  Open github.com/login/device ↗                       │
 │ 3  Waiting for you to approve on GitHub.      Cancel    │
 Databricks adds one step:
 │ 3  Enter the confirmation code   [ ________ ] [Confirm] │
```

- The tooling table, the "Workstation Readiness" checklist and the Omnigent bridge card leave the UI. If a required tool is missing, the Databricks column shows one line: "This install is missing git. Ask whoever installed PartyFact."
- In development the top bar keeps a small "Dev mode" tag.

### 2.7 The Agent sheet

Opened by "Agent ⚙" in the top bar or the panel header. A 480 px right sheet on desktop, full screen on a phone.

**Sketch G. Agent sheet.**

```
┌ Agent ──────────────────────────────────────── ✕ ┐
│ SKILLS                                        21 │
│ Skills the agent can use. New skills apply from  │
│ the next run.                                    │
│                                                  │
│ Built in · 18                                    │
│ ┌──────────────────────────────────────────────┐ │
│ │ Built-in skills are off.                     │ │
│ │ Turning them on adds 18 skills to            │ │
│ │ main.partyfact_you in your workspace.        │ │
│ │                [ Turn on built-in skills ]   │ │
│ └──────────────────────────────────────────────┘ │
│   validate-pirr   Checks a connector against…  Off│
│   databricks-apps Builds apps on Databricks…   Off│
│   Show all 18                                    │
│                                                  │
│ From Unity Catalog · 2                           │
│   uc-lineage      Reads table lineage…      In use│
│                                                  │
│ Added by you · 1                                 │
│   acme-style      Our PR conventions      In use ✕│
│                                                  │
│ [ + Add a skill ]   Upload · GitHub URL · Catalog│
│ ▸ Where skills are stored   main.partyfact_you   │
│──────────────────────────────────────────────────│
│ WORK                                             │
│ Pause new runs                            ( ○ )  │
│ Runs are being picked up. Last check 4s ago.     │
│──────────────────────────────────────────────────│
│ WHAT I'VE LEARNED                              3 │
│   "Always run pytest -q before a PR"             │
│   Learned automatically · all repos     [Remove] │
│   "Use squash merges on acme/conn"               │
│   Suggested in chat          [Use this] [Remove] │
└──────────────────────────────────────────────────┘
```

- **Skills are auto-listed.** The list is every skill the agent has, grouped by source. Each row is a name, one line and a status: "In use", "Off", "Waiting for your review" or "Couldn't load", with the reason.
- **Built-in skills (D5).** They are listed even when off. One click on "Turn on built-in skills" publishes them, because publishing writes to the owner's catalog and must be the owner's act. When the button is disabled the reason sits directly under it ("Choose where skills are stored first." or "Sign in with a code first."). Nothing is ever published automatically.
- **Add a skill.** Upload, GitHub URL or catalog name, then a review step that shows every file as plain text, then Approve. Skill approval stays in this sheet; it is not a Needs-you item.
- **Work.** One switch, "Pause new runs", and one status line.
- **What I've learned.** Each preference is the text the agent is told, where it came from, and Remove. A suggested one adds "Use this". The "suggest quarantined preference" form is removed; the owner tells the agent in chat instead.

### 2.8 Approvals

One native component, `ApprovalCard`, renders every kind. It appears in two places, bound to the same `approval_id`:

1. In **Needs you** on the Floor.
2. In the **agent panel**, directly under the agent turn that raised it.

Deciding in either place resolves both. A decided card collapses to a one-line receipt ("Approved 14:02", "Denied 14:02", "Answered 14:02").

**Security invariant 8 (D6).** Approve, Deny and Answer are native React buttons that call REST routes through `frontend/src/api/`. They are never A2UI actions and never rendered by `A2UISurface`. The A2UI catalog gets no approve or deny action. The agent turn carries only `approval_ids`; the panel looks each one up and renders the native card.

| Kind | Title | Controls | Notes |
|---|---|---|---|
| `run_proposal` | Approve this run? | Deny · **Approve run** | Lists each proposed run: repo, what to check, agent |
| `command` | Allow this command? | Deny (optional note) · **Hold to allow** | The browser re-hashes the command and sends the hash. A command that can never be allowed shows the server's reason and no Allow control. |
| `tool_write` | Allow this change? | Deny · **Allow** | Tool name and a plain-text preview of the arguments |
| `question` | The agent asks: | A text field · **Send** | Plain text only |
| `flagged_content` | Review flagged content | **Dismiss** | Source, score and whether it was blocked; opens the Guardrails sheet |
| a stopped run | Run stopped | Dismiss · **Try again** | Not an `ApprovalView`; it comes from `RunView.needs_you` |

All agent-written text is rendered as text nodes and carries one small "Agent-written text" tag.

The affected bay shows "Waiting for you" with a link that jumps to the card. It does not repeat the buttons.

**Sketch H. Approval cards.**

```
 In Needs you                                        In the agent panel
 ┌──────────────────────────────────────────────┐    ◎ I need to force-push to fix
 │ 05 ◎ acme/conn   Allow this command?          │      the branch history.
 │ $ git push --force origin main                │    ┌───────────────────────────┐
 │ Why: "the branch has a bad merge commit"      │    │ Allow this command?       │
 │ Agent-written text                            │    │ $ git push --force origin…│
 │                  [Deny]   ( Hold to allow )   │    │ [Deny]  ( Hold to allow ) │
 └──────────────────────────────────────────────┘    └───────────────────────────┘

 After a decision, both become:      05  Allowed 14:02 · git push --force origin main
```

### 2.9 Empty and first-run state (the tutorial level)

The test is a partner engineer's first session. They should understand it in seconds with no docs.

**The path:** connect Databricks and GitHub → ask the agent to validate a repo → approve the run → watch it come alive → step in if asked → collect the pull request.

The empty Floor shows five ghost stations. Each one fills only when its real condition is true. A sixth, "Step in", appears between Watch and Collect only if an approval actually arises.

| Station | It is done when | What the screen offers |
|---|---|---|
| 1 Connect | Background sign-in is on and GitHub is connected | The two `DeviceCodeCard`s inline, side by side |
| 2 Ask | The conversation has one owner turn | The composer, centre stage, with three example prompts that fill it without sending |
| 3 Approve | One run exists | The run proposal's `ApprovalCard` |
| 4 Watch | A run has reached Working | The first bay; a one-time hint points at "Omni session ↗": "Open the live session to watch or steer." |
| (Step in) | A pending approval for the run is decided | The card in Needs you |
| 5 Collect | A run has a pull request | The Shipped row: "PR #1 ↗" |

- The owner can chat before connecting. The Connect station says: "You can ask questions now. Starting a run needs both sign-ins."
- On the first send, the centre composer moves into the agent panel's dock position (§4), and the Floor takes its normal shape.
- The tutorial ends for good at the first shipped run, or when the owner clicks "Skip the walkthrough". It never returns (`localStorage["pf-first-run-done"]`).
- An install that already has runs never sees it.

**Sketch I. First run, desktop.**

```
┌──────────────────────────────────────────────────────────────────────────────────┐
│ ◎ PartyFact        ○ Databricks ┄┄ ○ GitHub ▾             ⌘K    ◐     Agent ⚙    │
├──────────────────────────────────────────────────────────────────────────────────┤
│ NEXT  Connect Databricks and GitHub to start.                                     │
│                                                                                   │
│     ◉━━━━━━━━○┄┄┄┄┄┄┄┄○┄┄┄┄┄┄┄┄○┄┄┄┄┄┄┄┄○                                        │
│   Connect     Ask      Approve    Watch    Collect                                │
│                                                                                   │
│   What do you want                                                                │
│   validated?                                          ·  ·  ·  ·  ·  ·  ·         │
│                                                       ·  ·  ·  ·  ·  ·  ·         │
│   ┌ DATABRICKS ─────────────┐ ┌ GITHUB ──────────────┐   01                       │
│   │ ● Signed in as you@…    │ │ ○ Not connected      │   ┌┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┐   │
│   │ Sign in with a code so  │ │ Needed so runs can   │   ┆ Your first run     ┆   │
│   │ runs keep going 24 h.   │ │ open pull requests.  │   ┆ appears here.      ┆   │
│   │ [ Sign in with a code ] │ │ [ Connect GitHub ]   │   └┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┘   │
│   └─────────────────────────┘ └──────────────────────┘                            │
│                                                                                   │
│   ┌───────────────────────────────────────────────────────────────────────────┐   │
│   │ validate org/repo: what to check                                        ➤ │   │
│   └───────────────────────────────────────────────────────────────────────────┘   │
│   (validate acme/connector: check the User-Agent)  (What does Connected ISV need?)│
│                                                          Skip the walkthrough     │
└──────────────────────────────────────────────────────────────────────────────────┘
```

On a phone the same content stacks: stations as a five-dot row, the two cards one above the other, the composer pinned to the bottom.

**The empty state after the tutorial** (no active runs, some shipped): the Next line reads "Tell the agent what to validate next.", Working shows one line "Nothing is running.", and Shipped lists the history.

### 2.10 Top bar, command palette, notifications

- **Top bar (56 px):** the mark and name, the Connections control, ⌘K, the theme toggle, "Agent ⚙". No refresh button (data refreshes itself; a failure shows in the Next line with "Try again"). The desktop-notifications toggle moves into the Agent sheet's Work section.
- **Command palette:** Go to run…, Show runs for <repo>, Group by status / repo, Ask the agent, Connections, Agent settings, Guardrails, Switch theme, Pause / resume new runs, and Home (Open the Floor while on Home, #271).
- **Toasts:** one at a time, under the Next line, for the result of an action ("Run cancelled."). Errors read "Couldn't … Try again." and never show a raw status code.
- **Browser tab title and desktop notifications:** keep `useAttentionTitle` and `useAttentionNotifications`, fed by approvals.

---

## 3. Component reconfiguration

### 3.1 File layout

```
frontend/src/
  api/            typed client, generated schema, http implementation      (new, S0)
    fake/         in-memory fakes and scenarios                             (new, S0)
  floor/          every Floorplan component, hook and floor.css             (new)
  cell/           the Cell (moves here from home/eventDisplay in S9)        (new, S8)
  motion/         GSAP runtime and motion helpers                           (kept, extended)
  a2ui/           A2UISurface                                               (kept)
  runs/           RunResults                                                (kept, restyled)
  terminal/       hidden, not deleted (D2)                                  (untouched)
  home/, components/, auth/, skills/, App.tsx   old UI, untouched until S9  (deleted in S9)
```

New classes use the prefix `fp-` and live in `floor/floor.css`. The old `codaf-*` rules in `styles.css` are not edited before S9.

### 3.2 Existing components and sections

| Existing | Verdict | New name | What it becomes |
|---|---|---|---|
| `main.tsx` | Keep | same | S9 drops font weights no rule still uses |
| `home/Root.tsx`, `home/routes.ts` | Restyle | `Root`, `routes` | S0 adds the `floor` route. S9 makes it the default and adds the legacy redirect map |
| `home/Home.tsx`, `HomeReadout.tsx`, `PageShell.tsx` | Delete (S9) | none | The marketing page is dropped |
| `home/HomeSections.tsx` | Merge (S6), delete (S9) | `GuardrailsSheet` | The five-layers text and "what these layers do not catch" |
| `home/Launch.tsx`, `RequestBeam.tsx` | Merge (S6), delete (S9) | `FirstRun` | The request field becomes the centre composer |
| `home/SignInStep.tsx` | Merge (S3), delete (S9) | `DeviceCodeCard` | The Databricks column |
| `home/secureCodeClient.ts` and `.fake.ts`, `installStatus.ts` | Merge (S0), delete (S9) | `api/` | Folded into `ConnectionsView` |
| `home/handoff.ts` | Delete (S9) | none | No hand-off between pages remains |
| `home/tracks.ts` | Keep | `floor/tracks.ts` | Track labels for the focused bay |
| `home/theme.ts` | Keep | `floor/theme.ts` | Unchanged behaviour |
| `home/home.css` | Delete (S9) | none | The `--pf-*` tokens the Cell reads move to `:root` (§5.4) |
| `App.tsx` sidebar nav :2069-2233 | Delete (S9) | none | No navigation. Pause moves to the Agent sheet; theme to the top bar; status chips are removed |
| `App.tsx` header :2235-2326 | Replace | `TopBar` | Mark, `ConnectionsControl`, ⌘K, theme, Agent |
| `App.tsx` LiveEventStrip mount :2329 | Delete (S9) | none | Nothing replaces it; live state is on each bay |
| `App.tsx` Chat :2387-2590 | Replace | `AgentPanel` | Mode toggle, New Thread, History rail and factory select are gone |
| `App.tsx` Factories :2605-2740 | Delete (S9) | none | Repo and intent come from chat (decision in the brief) |
| `App.tsx` Settings :2769-2823 | Replace | `ConnectionsPopover`, `AgentSheet` | Two overlays |
| `App.tsx` terminal mount :2749-2767 and its handlers | Extract (S9) | `terminal/TerminalHost.tsx` | Unmounted and unrouted. See §3.4 |
| `App.tsx` (the rest: ~60 `useState`, fetch handlers) | Delete (S9) | `floor/use*.ts` hooks | Not refactored in place; the new hooks are written against `api/` |
| `components/LiveEventStrip.tsx` | Delete (S9) | none | Replaced by `CellGlyph` and `Cell` |
| `eventAdapters/runsToEventModel.ts` | Delete (S9) | `cell/runToCellModel.ts` | One run, not all runs |
| `components/RunsPanel.tsx` | Replace | `Floor`, `RunBay`, `ShippedRow`, `RunFeed` | Pure helpers (`formatRelativeTime`, `formatTranscriptLine`, `parseSseTranscript`) move to `floor/runText.ts` |
| `runs/RunResults.tsx` | Keep, restyle | `RunResults` | Inside a focused bay and an expanded `ShippedRow`; the `target` prop is removed (D4) |
| `components/AttentionQueue.tsx` | Replace | `NeedsYou`, `ApprovalCard` | `getting_started` → `FirstRun`; `auth_warning`, `paused_auth`, `stale_heartbeat` → the Next line; `in_review` → Shipped; `ticket_approval` → `run_proposal` |
| `components/SetupPanel.tsx` | Delete (S9) | `DeviceCodeCard` | The tooling table, readiness checklist and Omnigent card leave the UI |
| `auth/SecureCodeSignIn.tsx` | Replace | `ConnectionsPopover` (Databricks column) | `formatRenewsUntil` moves to `floor/connectionsText.ts` |
| `skills/SkillsView.tsx` | Replace | `SkillList`, `AddSkill` in `AgentSheet` | The review card keeps its plain-text rendering |
| `components/PreferencesPanel.tsx` | Replace | `LearnedList` in `AgentSheet` | The suggest form is removed |
| `components/CommandPalette.tsx` | Keep, restyle | `CommandPalette` | New command list (§2.10) |
| `components/StatusPill.tsx` | Replace | `StateMark` | Shape plus word |
| `components/ThemeToggle.tsx`, `Icons.tsx`, `PartyFactMark.tsx` | Keep | same | Restyled to the new tokens |
| `components/NoticeBanner.tsx` | Replace | `Toast` | One at a time, under the Next line |
| `components/ChatStarterChips.tsx` | Merge | `FirstRun` | Three example prompts in the `validate org/repo: …` form |
| `a2ui/A2UISurface.tsx` | Keep | same | Adds a `preferredWidth` callback. Renders no approval control (D6). S9 removes `open_factory_form` and `sync_factory_issues` from the catalog, in step with the backend parity test |
| `home/eventDisplay/{EventDisplay,EventDisplaySvg,eventScene,geometry,model}` | Evolve (S8), move (S9) | `cell/{Cell,CellSvg,cellScene,geometry,model}` | A single-run mode is added beside the existing behaviour, so Home keeps working until S9 |
| `home/motion.ts` | Split | `motion/floorMotion.ts` | `BEAT_MS`, `PF_EASE` and `cubicBezier` move to `motion/`; the Home collision and vertex code is deleted in S9 |
| `motion/gsapMotion.ts`, `gsapRuntime.ts`, `useMotion.ts` | Keep, extend | same | New helpers in §4 |
| `home/MotionSlot.tsx` | Delete (S9) | none | Design-time scaffold |
| `hooks/useLiveRefresh.ts`, `useAttentionTitle.ts`, `useAttentionNotifications.ts` | Keep | same | Fed by the new hooks |
| `terminal/*` | **Keep, untouched (D2)** | same | Hidden: no mount, no route, no palette command |
| `styles.css` | Keep, extend | same | Tokens are added in S0; old rules are removed in S9 |

### 3.3 New components

All live in `frontend/src/floor/` unless noted. "State" means local component state; data comes from the hooks below.

| Component | Props | State |
|---|---|---|
| `ApiProvider` (`api/`) | `api: PartyFactApi`, `children` | none |
| `FloorShell` | none | `agentSize: "pill" \| "dock" \| "wide" \| "full"`, `agentAuto: boolean`, `overlay: "connections" \| "agent" \| "guardrails" \| "palette" \| null`; `focusedRunId`, `repoFilter`, `group` come from the hash |
| `TopBar` | `connections`, `onOpen(overlay)`, `theme`, `onToggleTheme` | none |
| `NextLine` | `connections`, `approvals`, `runs`, `worker`, `loadError`, `firstRunStep` | none (derived; `aria-live`) |
| `Floor` | `runs`, `repos`, `approvals`, `group`, `repoFilter`, `focusedRunId`, handlers | none |
| `RepoBar` | `repos: RepoSummary[]`, `selected: string \| null`, `group`, `onSelect`, `onGroup` | overflow menu open |
| `RepoLane` | `repo: RepoSummary`, `runs`, `approvals`, handlers | `collapsed` |
| `Section` | `label`, `count`, `children` | none |
| `NeedsYou` | `approvals`, `stoppedRuns`, handlers | none |
| `ApprovalCard` | `approval: ApprovalView`, `compact?: boolean`, `onApprove`, `onDeny`, `onAnswer`, `onDismiss` | `note`, `answer`, `busy`, `error` |
| `HoldButton` | `label`, `onConfirm`, `ms = 600`, `disabled?` | `progress`; `twoStep` when reduced motion or a keyboard press |
| `RunBay` | `run: RunView`, `focused`, `showRepo`, `onFocus`, `onCancel`, `onRetry` | none |
| `RunDetail` | `run: RunView`, `events: RunEventView[]`, `live: boolean`, `onClose` | none |
| `StationTrack` | `state`, `stage`, `lastEventAt`, `eventCount` | none |
| `StateMark` | `state` | none |
| `CellGlyph` | `agent`, `state`, `stage`, `guardrails` | none (static SVG, 40 px) |
| `RunLinks` | `sandbox`, `omniSession`, `traceUrl`, `workspaceHost` | none |
| `RunFeed` | `events: RunEventView[]`, `live`, `endState` | `following` (tail-follow) |
| `ShippedRow` | `run: RunView`, `expanded`, `onToggle` | none |
| `StoppedList` | `runs: RunView[]` | `open` |
| `Cell` (`cell/`) | `run: RunView`, `pulseKey: number`, `className?` | `renderer: "svg" \| "webgl"` |
| `AgentPanel` | `conversation`, `approvals`, `size`, `onSize`, `onSend`, `onLoadOlder`, approval handlers | `userSized: boolean` |
| `TurnList` | `turns: TurnView[]`, `approvals`, `inFlight`, `onPreferredWidth` | none |
| `AgentComposer` | `onSend`, `busy`, `placeholder`, `autoFocus?` | `draft` |
| `ConnectionsControl` | `connections`, `onOpen` | none |
| `ConnectionsPopover` | `connections`, flow handlers, `onClose` | none |
| `DeviceCodeCard` | `provider: "databricks" \| "github"`, `title`, `statusLine`, `flow: DeviceFlowView \| null`, `primaryLabel`, `onStart`, `onConfirm?`, `onCancel`, `onDisconnect?` | `copied`, `confirmationCode` |
| `AgentSheet` | `agent: AgentView`, handlers, `onClose` | none |
| `SkillList` | `skills`, `builtin`, `onTurnOnBuiltin`, `onRemove` | `expandedGroup` |
| `AddSkill` | `location`, `pending`, `onValidate`, `onApprove`, `onDiscard` | `source: "upload" \| "git" \| "uc"`, `file`, `url`, `name`, `step` |
| `SkillsLocation` | `location`, `onSave` | `draft` |
| `WorkSwitch` | `worker`, `onPause`, `onResume`, `notifications`, `onToggleNotifications` | none |
| `LearnedList` | `preferences`, `onUse`, `onRemove` | none |
| `FirstRun` | `connections`, `conversation`, `runs`, `approvals`, flow handlers, `onSend`, `onSkip` | none (the step is derived) |
| `GuardrailsSheet` | `run?: RunView`, `onClose` | none |
| `Toast` | `tone`, `text`, `onDismiss` | none |

**Hooks (`floor/`).** Each reads the API through `useApi()` and nothing else.

| Hook | Returns |
|---|---|
| `useRuns(repoFilter)` | `{ runs, repos, shippedTotal, loadState, loadMoreShipped, cancel, retry, dismiss }` |
| `useRunEvents(runId \| null)` | `{ events, live, endState }` |
| `useApprovals()` | `{ approvals, approve, deny, answer, dismiss }` |
| `useConnections()` | `{ connections, startDatabricks, confirmDatabricks, signOutDatabricks, startGitHub, cancelGitHub, disconnectGitHub }` |
| `useConversation()` | `{ conversation, send, loadOlder, inFlight }` |
| `useAgent()` | `{ agent, turnOnBuiltin, saveLocation, validateSkill, approveSkill, discardSkill, removeSkill, pause, resume, usePreference, removePreference }` |
| `useFloorRoute()` | `{ focusedRunId, overlay, repoFilter, group, navigate }` |
| `useFirstRunStep(...)` | the current tutorial step, or `null` |

### 3.4 The hidden terminal (D2)

- The Floor never mounts `TerminalView` and has no route or palette command for it.
- No file in `frontend/src/terminal/` is edited, and the `--console-*` tokens stay in `styles.css`.
- The terminal's wiring currently lives inside `App.tsx` (sessions, UG status, create and close handlers). When S9 deletes `App.tsx`, that wiring moves, unchanged in behaviour, into one new file, `frontend/src/terminal/TerminalHost.tsx`. This is the only addition to that folder. Nothing imports it until the owner brings the terminal back.
- The removed "Open Sandbox SSH" button is replaced by the Sandbox and Omni session links.

---

## 4. The motion system

### 4.1 Rules

1. **Every animation names the real state that triggers it.** No trigger, no animation.
2. **Nothing loops.** Each animation plays once per state change and stops. One exception, by the owner's decision (#293): the conveyor's belt runs for as long as its run is really working (#29), and stops with it.
3. **One clock, one curve.** The beat is 70 ms; the curve is `cubic-bezier(0.16, 1, 0.3, 1)` (`--ease-out`). One overshoot curve, `--ease-snap`, is used for exactly two moments: approve and ship.
4. **Input is never blocked.** Animations use `transform`, `opacity`, `clip-path` and SVG stroke properties. An element is interactive at its final position from frame one.
5. **Interruptible.** A new state kills the running tween and goes to the new end state.
6. **Coalesced.** Several changes in one refresh are staggered by one beat. One refresh produces at most one "ship" sweep.
7. **Hidden tab or off-screen.** Nothing is queued. On return the final state is shown.
8. **Reduced motion.** `prefersReducedMotion()` and the CSS media query both apply. Colour and text changes that confirm an action remain; movement does not.
9. **GSAP is lazy.** `loadGsap()` keeps its 1.5 s deadline; if GSAP has not arrived, the final state is shown.

### 4.2 Animations

| # | Animation | Trigger (real state) | Tool, and why | Duration, easing | Reduced-motion fallback |
|---|---|---|---|---|---|
| 1 | Composer hand-off | The first turn is sent from `FirstRun` | GSAP FLIP (rect to rect): shows the composer is the same control | 420 ms, ease-out | The composer is simply in the panel |
| 2 | Bay spawn | A run proposal is approved and its run appears in `listRuns` | GSAP FLIP from the approval card to the new bay: shows cause | 420 ms, ease-out | The bay appears with a static outline for 1 s |
| 3 | Station advance | `RunView.state` or `stage` changes | SVG `stroke-dashoffset` on the track, then the station fills: crisp and cheap | 280 ms, ease-out | Instant fill |
| 4 | Event tick | `RunView.event_count` rises, or a `RunEventView` arrives; at most one per 500 ms | An SVG dot travels the active segment: progress the owner can feel | 420 ms, linear | None; "4s ago" updates |
| 5 | Quiet | No event for 60 s on a working run | The active station goes hollow, with the words "quiet 1m" | Instant | Same |
| 6 | Link reveal | `sandbox.url` or `omni_session.url` becomes non-null | SVG underline draws left to right; the arrow moves 4 px | 280 ms, ease-out | Instant |
| 7 | Link retire | `sandbox.state` becomes `deleted` | The underline retracts; the text becomes "Sandbox deleted 14:02" | 140 ms, ease-out | Instant |
| 8 | Your turn | A pending approval arrives for a run | The bay outline turns Lava (colour only); one SVG ring ping on the state mark; the Needs-you section grows in height | Ping 700 ms once; height 280 ms, ease-out | Colour change; the card is simply there |
| 9 | Hold to allow | Pointer or key held on `HoldButton` | SVG ring fills around the button: makes a risky decision deliberate | 600 ms, linear; 140 ms retract on release | Two steps in place: "Allow", then "Confirm allow" |
| 10 | Approve snap | The decision request succeeds | GSAP scale to 0.97 and back; the card collapses to its receipt | 140 ms, ease-snap; then 280 ms, ease-out | The receipt replaces the card |
| 11 | Deny | The deny request succeeds | The card collapses to its receipt; no snap | 280 ms, ease-out | The receipt replaces the card |
| 12 | Ship | `state` becomes `in_review` or `done` with a real `pr.url` | GSAP FLIP of the row from Working to the top of Shipped; the Shipped count ticks up; one Lava hairline sweeps the row's bottom edge and fades | 420 ms, ease-out; tick 280 ms; sweep 700 ms, once, ease-snap on the landing | The row is in Shipped; a live region says "Pull request opened for <repo>." |
| 13 | Stop | `state` becomes `failed` | An amber 2 px left edge and the amber mark fade in. No shake. | 250 ms, ease-out | Instant |
| 14 | Cancelled | `state` becomes `cancelled` | The row fades to muted ink and moves to Stopped | 280 ms, ease-out | Instant |
| 15 | Panel stretch | `preferredWidth` from the newest turn, or the owner's resize | GSAP on `clip-path` and `transform`. The panel content is laid out at its final width first, so text does not reflow per frame; the Floor column is fixed, so it never reflows | 420 ms, ease-out | Instant width |
| 16 | Floor dim | The panel reaches Wide or Full | Floor opacity to 0.4, set `inert` | 280 ms, ease-out | Instant |
| 17 | Streaming text | An SSE update changes the in-flight turn's surface | Each new chunk fades in (not a per-character typewriter, which would fake the pace); a Lava caret bar sits at the end while `status` is `streaming` | 140 ms per chunk | Text appears; the caret is static |
| 18 | Waiting on the agent | A turn is in flight with no surface yet | A mono elapsed timer and the step label | Ticks once a second | Same |
| 19 | Connection made | A device flow completes (`state` becomes `on` or `connected`) | The dot fills; an SVG hairline joins the two dots when both are connected | 280 ms, ease-out | Instant |
| 20 | Code copied | The clipboard write resolves | The button label swaps to "Copied" for 2 s | Instant | Same |
| 21 | Tutorial station | Its real condition becomes true | The station fills and the track draws to the next | 280 ms, ease-out | Instant |
| 22 | Run focus | The hash becomes `#floor/run/<id>` | View Transitions API where available, otherwise a fade; then the Cell's camera dollies in (§4.3) | 280 ms; fade 140 ms | Instant |
| 23 | Lane collapse | The owner toggles a lane | Height and chevron rotate | 280 ms, ease-out | Instant |
| 24 | Chip select / group switch | The filter or grouping changes | Rows cross-fade; no travel, because rows change identity | 140 ms | Instant |
| 25 | Count tick | Any section or chip count changes | GSAP number snap | 280 ms, ease-out | Instant |
| 26 | Overlay presence | A popover or sheet opens or closes | The existing `useOverlayPresence` (`revealOverlay`, `dismissOverlay`) | Existing values | Instant |
| 27 | Toast | An action resolves | The existing `revealNotice` | Existing values | Instant |
| 28 | Press | Pointer down on any button | CSS `transform: scale(0.98)` | 70 ms | None |
| 29 | Working belt (#293) | `RunView.state` is `running` or `publishing`, with an event in the last 60 s; the view was just read (not while PartyFact can't be reached); the tab is visible | The conveyor glyph moves, all CSS on the SVG with no script per frame: its belt links travel the loop, its five rollers turn, and its work piece is held at its stop, then rides towards the next and is replaced; the stop itself moves when `stage` changes | One link per 560 ms and one roller turn per 1,190 ms, linear; the piece's cycle 1,120 ms; all for as long as the run works. The stop's move 420 ms, ease-out, once | A still frame: the belt and the work piece at its stop |

### 4.3 The signature three.js moment: the Cell

**Verdict: evolve `eventScene.ts`; do not replace it.** It already does the hard, constraint-bearing work:

- It renders on demand and issues no GL draw calls at rest.
- It pauses through `IntersectionObserver` and `visibilitychange`.
- It falls back to SVG on `webglcontextlost`, with no WebGL, and under reduced motion.
- It has an SVG twin (`EventDisplaySvg`) that draws the identical picture from the same `geometry.ts`, with tests.
- Its encoding is already the product's: green Claude Code, blue Codex, amber stop, solid landed block.

**What changes: the unit.** Today the detector draws every run as one "event". The Cell draws **one run**: its Sandbox as the barrel, seen end-on.

| Element | Meaning | Real state |
|---|---|---|
| The five rings | The five guardrail layers (unchanged) | Fixed |
| The run's line, growing from the core outward | How far the run has got | `stage`: queued = a dot at the core; sandbox = ring 1; working = rings 2 to 4, advancing with events on a bounded scale; publishing = ring 5 |
| A highlight travelling along the line | One real event | `pulse()` is called once per `RunEventView`, coalesced to one per 500 ms |
| Amber bars at ring 2 | A command the hooks denied | `guardrails.hook_denials_total > 0` |
| Amber bars at ring 3 | Content the judge blocked | `guardrails.judge_blocked_total > 0` |
| Amber outline at ring 3 | Content the judge flagged but let through | `guardrails.judge_flagged_total > 0` |
| A dashed line | The run is waiting for the owner | `needs_you !== null` |
| A solid block on the outer band | Results landed | `pr !== null` |
| An amber block on the outer band | The run stopped | `state === "failed"` |
| Line colour | The coding agent | `agent` |

**New code.**

- `cell/runToCellModel.ts`: `RunView` → the existing `EventModel` with one run, its stops and flags, and an accessible description in words.
- `cellScene` options: `progress` (0 to 5, the ring reached) and a `pulse()` method on the handle.
- A focus dolly: the existing camera spring moves in once when the bay opens, and tilts a few degrees with the pointer.

**Budget and behaviour.**

- One WebGL context for the whole app, mounted only in the focused bay. Every other bay uses the static 40 px `CellGlyph`.
- The three.js chunk loads on the first bay focus, never in the main entry.
- No events means no frames. A finished run renders one frame.
- On a phone, and when the cut list (§8) bites, the Cell is the SVG picture.
- The Cell is `role="img"` with the description from `runToCellModel`; the activity log beside it says the same facts in text.

---

## 5. The visual system

### 5.1 Type

Keep DM Sans and DM Mono: self-hosted, on brand, and already enforced by `styles.test.ts`. The Floor uses weights 400 and 500 only.

| Role | Size / line | Face and weight | Tracking | Used for |
|---|---|---|---|---|
| Display | 56 / 60 | Sans 500 | −0.03em | The first-run headline; one oversized element per screen |
| Title | 22 / 28 | Sans 500 | −0.01em | Sheet and popover titles; the focused bay header |
| Body | 15 / 24 | Sans 400 | 0 | Conversation text, descriptions (up from 14) |
| UI | 13 / 20 | Sans 500 | 0 | Buttons, chips, row text |
| Label | 11 / 16 | Mono 500, uppercase | +0.08em | Section names, bay numbers, column heads |
| Data | 13 / 20 | Mono 400, tabular | 0 | Run ids, times, commands, counts |
| Code | 28 / 32 | Mono 500 | +0.12em | Device codes |

On a phone, Display drops to 36 / 40.

### 5.2 Spacing, radius, borders

- **Spacing.** A 4 px base: 4, 8, 12, 16, 24, 32, 48, 72.
- **Radius.** 3 px on controls (the Home `--pf-radius`; the old workstation mixes 4, 6, 7, 8 and 10). 0 on rows and bays. 6 px on sheets and popovers. Fully round only for dots and the hold ring.
- **Borders.** Rows are separated by 1 px `--rule` hairlines. `--rule-strong` marks the focused bay. 1 px Lava marks "your turn". There are no cards on the Floor; the only boxed elements are approval cards, the composer, popovers and sheets.
- **Shadows.** Only `--shadow-lg`, on popovers and sheets.
- **Focus.** A 2 px `--ink` ring with a 2 px offset on every interactive element.
- **Touch.** 44 px minimum targets on a phone.

### 5.3 Glass, grid, noise

- **Glass.** Two uses only: the top bar (the existing `--topbar-glass`) and the agent panel at Wide or Full (`--panel-glass`).
  - `--panel-glass` alpha is **0.94**. At 0.88, `--ok` and `--accent-ink` text fall below 4.5:1 over a worst-case backdrop (computed: 4.22 and 4.17). At 0.94 every text token clears 4.5:1 in both themes (lowest: `--ok` in light, 4.77).
  - `backdrop-filter: blur(20px) saturate(1.2)`, inside `@supports`; without it the panel is solid `--surface`.
- **Grid.** A static CSS dot grid under the Floor: 1 px dots at a 24 px pitch, masked to fade at the edges. It is a background image, costs no frames, and is not text.
- **Noise.** None.

### 5.4 Token changes in `styles.css`

**Kept unchanged.** Every existing colour token in both themes: `--canvas`, `--rail`, `--surface`, `--surface-subtle`, `--control`, `--ink`, `--ink-secondary`, `--ink-muted`, `--rule`, `--rule-strong`, `--accent`, `--accent-hover`, `--accent-ink`, `--on-accent`, `--accent-tint`, `--accent-border`, the `--ok`, `--warn`, `--err` and `--info` families, `--hit`, `--on-hit`, `--shadow-lg`, `--scrim`, `--topbar-glass`, `--ease-out`, `--dur-fast`, `--font-sans`, `--font-mono`, and **all `--console-*` tokens (D2)**.

**The Lava rule stays.** Lava is a fill with Navy text on it (`--on-accent`); white on Lava is 3.6:1. Lava-coloured text uses `--accent-ink`.

**Added in S0 (additive; nothing is removed before S9).**

| Token | Light | Dark | Purpose |
|---|---|---|---|
| `--beat` | `70ms` | same | The one clock |
| `--dur-1` | `140ms` | same | 2 beats |
| `--dur-2` | `280ms` | same | 4 beats |
| `--dur-3` | `420ms` | same | 6 beats |
| `--dur-4` | `700ms` | same | 10 beats |
| `--ease-snap` | `cubic-bezier(0.34, 1.4, 0.64, 1)` | same | Approve and ship only |
| `--space-1` … `--space-8` | `4px 8px 12px 16px 24px 32px 48px 72px` | same | Spacing scale |
| `--radius` | `3px` | same | Controls |
| `--radius-lg` | `6px` | same | Sheets, popovers |
| `--bar-h` | `56px` | same | Top bar |
| `--floor-w` | `720px` | same | The fixed Floor column |
| `--agent-w-dock` | `400px` | same | Agent dock |
| `--agent-w-wide` | `min(760px, 60vw)` | same | Agent wide |
| `--agent-rail` | `88px` | same | The bay rail beside a full panel |
| `--panel-glass` | `rgba(255, 255, 255, 0.94)` | `rgba(17, 41, 47, 0.94)` | Agent panel over the Floor |
| `--glass-blur` | `20px` | same | Backdrop blur |
| `--grid-dot` | `rgba(11, 32, 38, 0.10)` | `rgba(249, 247, 244, 0.08)` | The registration grid |
| `--agent-claude` | `#00875c` | `#00a972` | Equals `--pf-claude` |
| `--agent-codex` | `#2272b4` | `#4ba3e3` | Equals `--pf-codex` |
| `--stop` | `#a86b00` | `#ffab00` | Equals `--pf-deposit`: the amber stop mark |
| `--turn` | `var(--accent)` | same | "Your turn": the only non-button use of Lava |
| `--focus-ring` | `2px solid var(--ink)` | same | Keyboard focus |

**Light and dark mapping.** Oat canvas with Navy ink in light; Navy canvas with Oat ink in dark. Lava is identical in both. The state colours keep their existing light and dark values.

**Changed in S9 only.**

- The `--pf-*` set that the Cell reads moves from `.pf-page` / `.pf-tokens` in `home.css` to `:root` in `styles.css`, when `home.css` is deleted.
- `--edge-light`, `--press` and `--shadow-sm` are removed only if no remaining rule (including the terminal's) uses them.
- The DM Sans 600 and 700 imports in `main.tsx` are removed only if no remaining rule uses those weights.

**Tests.** `styles.test.ts` keeps the `--pf-*` equality check and the 4.5:1 check, and gains: every text token on `--panel-glass` composited over the opposite theme's ink; `--agent-*` and `--stop` equal to their `--pf-*` sources; every `fp-*` class the Floor renders has a rule.

---

## 6. Copy

Plain words replace every jargon string seen in the recording and the code.

### 6.1 Navigation and structure

| Old | New |
|---|---|
| Partner validation factory (subtitle) | Removed |
| Attention Queue | Needs you |
| Chat | Agent |
| Factories & Runs / "Factories (1) & Live Runs (0)" | Runs |
| Skills (page) | Agent → Skills |
| Browser Terminal | Hidden |
| Settings / Connections & Auth / Setup & Auth | Connections |
| Learned Preferences (0) | What I've learned |
| "0 runs · 1 factory" | Removed; counts sit on each section |
| Command Palette | ⌘K (label: "Search and commands") |
| Refresh state | Removed |
| Open workstation | Removed |

### 6.2 Live event strip

| Old | New |
|---|---|
| Live event | Removed |
| "No runs yet. Each approved run draws one line here." | Working: "Nothing is running." First run: "Your first run appears here." |
| Show Live Event / Hide Live Event | Removed |

### 6.3 Agent conversation

| Old | New |
|---|---|
| Ask Genie (Non-Code) / Plan Coding Task | Removed; the agent decides |
| New Thread | Removed |
| History · "Saved threads appear here automatically in Lakebase so you never lose context." | Removed; "The agent remembers this conversation." (shown once, at the top of an empty conversation) |
| Untitled session | Removed |
| "Start a conversation" + the paragraph naming Genie One MCP and Claude Opus 5.5 | "What do you want validated?" |
| Target Factory (select) | Removed |
| "Unified PartyFact Prompt" (accessible name) | "Message to the agent" |
| "Ask Genie One a read-only data or workspace question..." / "Describe the feature or bug to plan & iterate on coding tickets..." / "Reply to refine or ask a follow-up..." | "Tell the agent what to validate…" (first run: "validate org/repo: what to check") |
| Submit / Working… | Send / Sending… |
| "Genie One is searching workspace docs & data… (7s)" | "<the agent's step> · 0:07", for example "Asking Genie · 0:07" |
| "Claude Opus 5.5 is streaming & planning… (7s)" | "Thinking · 0:07" |
| Running orchestrator (accessible name) | "The agent is working" |
| "A turn is still finishing in another thread" | Removed |

### 6.4 Factories (all removed)

| Old | New |
|---|---|
| Register a factory / + Register a factory / Create Factory | Removed. The owner types `validate org/repo: what to check` |
| Factory ID (e.g. analytics-bot) / Display Name / owner/repo | Removed |
| Factory intent... | Removed; the part after the colon is what the run checks |
| Execution Target: sandbox / in_app | Removed; every run goes to a Sandbox |
| "sandbox / superpowers / v1" | Removed |
| Sync GitHub Issues / Syncing… | Removed |
| The raw 404 on sync | Gone with the feature |

### 6.5 Connections

| Old | New |
|---|---|
| "Signed in · renews until 18:03 tomorrow" (header pill) | Two dots; in the popover: "Runs keep going until 18:03 tomorrow." |
| Auth: RUNNING | Removed |
| GitHub: datasciencemonkey (sidebar chip) | In the popover: "Connected as datasciencemonkey" |
| "Production (SSO + signed OIDC token)" | Removed |
| "Dev mode (local owner)" / "Dev bypass" / "CODAF_DEV_MODE=true: local owner, no JWKS check" | "Dev mode" (development only) |
| Workstation Readiness · "3 / 4 complete" | Removed |
| Databricks SSO Session / Databricks Workspace Session | Databricks |
| Connected (SSO) | "Signed in as you@partner.com" |
| "Signed in via Databricks SSO (interactive OBO). Background runs use Sign in with secure code in the header." | "Sign in with a code so runs keep going for 24 hours." |
| Sign in with secure code / Secure-code sign-in | Sign in with a code |
| "Workers run as you (OBO, limited) until you sign in" / "Workers: running as you (OBO, limited)" | "Runs stop when you close this page. Sign in with a code to keep them going." |
| "Background work runs as you with the secure-code sign-in" | "Runs keep going until 18:03 tomorrow." |
| "Your secure-code sign-in ended after 24 hours" / "Your sign-in has expired." | "Your sign-in ended. Sign in again to keep runs going." |
| "Secure-code sign-in isn't available on this app." | "Signing in with a code isn't turned on for this workspace. Ask your admin." |
| "Enter this code" / Confirmation code | "Copy this code" / "Enter the confirmation code" |
| "That sign-in expired. Start again." | Kept |
| GitHub In-Memory Auth | GitHub |
| "GitHub In-Memory Session (zero disk, zero workflow scope)" | "GitHub" |
| "Not signed in — required for issue mirror sync and Git Data API PR publishing." | "Connect GitHub so runs can open pull requests." |
| Sign In to GitHub / Waiting for GitHub… | Connect GitHub / Waiting for GitHub… |
| "Enter code on GitHub:" | "Copy this code" |
| Copy Code / Copied | Copy / Copied |
| "Polling GitHub automatically — this completes as soon as you approve in your browser." | "Waiting for you to approve on GitHub." |
| Clear GitHub Session | Disconnect |
| "GitHub OAuth App not configured yet — set CODAF_GITHUB_CLIENT_ID (an OAuth App with Device Flow enabled) in databricks.yml to enable PR publishing." | "GitHub isn't set up on this install. Ask whoever installed PartyFact." |
| Not configured | Not set up |
| Required Container Tools / Container Tooling Checklist / Min Version / Installed / Not installed / "Tooling manifest unavailable" | Removed. Only if a required tool is missing: "This install is missing <tool>. Ask whoever installed PartyFact." |
| Factory Registered | Removed |
| "Omnigent Local Agent Bridge (Optional)" and its text naming `CODAF_ENABLE_OMNIGENT_HOST` | Removed |
| Auth Attention · "Databricks session state is UNAUTHENTICATED. Sign in with secure code again to keep unattended Sandboxes running." · Open Setup & Auth | Next line: "Sign in again to keep runs going." [Sign in] |
| "Could not sync workstation state: Backend unreachable." · Retry | "Can't reach PartyFact." [Try again] |
| Reconnecting… · "Live updates hit a network blip; retrying in the background" | "Reconnecting…" |

### 6.6 Runs

| Old | New |
|---|---|
| "<factory> #<issue>: <title>" | "<repo> · <what to check>" |
| queued / dispatched / running / publishing | Queued / Starting / Working / Publishing |
| awaiting input / needs human / paused auth | Waiting for you |
| in review / done | Shipped |
| failed | Stopped |
| cancelled / closed unmerged | Cancelled / Closed without merging |
| "sandbox" (target pill) | Removed |
| "attempt 2" | "2nd try" (shown from the second) |
| View transcript / Hide transcript / "Transcript · <run_id>" | Activity |
| "Connecting to the run stream…" | "Connecting…" |
| "No events were recorded for this run." | "Nothing was recorded for this run." |
| Live / Ended (done) / Disconnected | Live / Ended / Reconnecting… |
| Open Sandbox SSH + the raw `ssh` command | "Sandbox ↗" and "Omni session ↗" |
| (new) | "Sandbox starting…" · "Sandbox deleted 14:02" · "Session ended 14:02" |
| Open Pull Request ↗ | "PR #41 ↗" |
| Cancel Run / Retry Run | Cancel / Try again |
| "Why it failed" / "Why it needs you" | "Why it stopped" / "What it needs" |
| Raw untrusted report | Raw report |
| "hook denial(s) at ring 2, locked hooks" | "1 command blocked" |
| "the injection judge blocked N output(s) at ring 3" | "N pieces of content blocked" |
| "the injection judge flagged N output(s) at ring 3, not blocked" | "N pieces of content flagged, not blocked" |
| Worker id / "epoch 3" / "Last heartbeat …" | Removed; Next line: "Runs aren't being picked up right now. Last seen 4m ago." |

### 6.7 Approvals

| Old | New |
|---|---|
| "Attention Queue (3)" | "Needs you 3" |
| All clear | Removed (the section is hidden when empty) |
| "Untrusted Agent Commands — PartyFact's guard blocked these calls; …" | "Allow this command?" + the tag "Agent-written text" |
| "Untrusted Agent Proposal — the main agent asks to launch these…" | "Approve this run?" |
| "Untrusted Agent Question — plain text only (no formatting or …)" | "The agent asks:" |
| "MCP tool" (write approval) | "Allow this change?" |
| "Never approvable: PartyFact self-protection (…)" | "This command can't be allowed: it would change PartyFact itself." |
| Approve / Reject | Approve run or Allow / Deny |
| Dismiss (proposal) | Deny |
| Inspect Stream | Removed; the card links to its bay |
| Welcome to PartyFact · Get started · Ask Genie · Register a factory · Connect GitHub | The first-run stations: Connect · Ask · Approve · Watch · Collect |

### 6.8 Agent sheet

| Old | New |
|---|---|
| "The main agent reads these through the Unity Gateway Skills MCP; workers get them on their next run." | "Skills the agent can use. New skills apply from the next run." |
| Loading skills… / "Couldn't load skills" | "Loading…" / "Couldn't load skills. Try again." |
| Where skills live · "Choose a catalog. PartyFact creates your own schema in it." | "Where skills are stored" · "Pick a catalog. PartyFact makes a schema for you inside it." |
| Save catalog | Save |
| "Choose a catalog to see your skills." (while the field is filled) | "Save the catalog to list your skills." |
| "Sign in to list the skills in Unity Catalog." | "Sign in with a code to list your skills." |
| Bundled skills · "The Databricks and Partner AI Dev-Kit skills PartyFact ships, not yet in your schema." | "Built in" · "Built-in skills are off. Turning them on adds 18 skills to <catalog>.<schema> in your workspace." |
| Publish bundled skills (disabled, no reason) | "Turn on built-in skills", with the reason under it when disabled |
| "Publishing the bundled skills…" | "Turning on built-in skills…" |
| In your schema (3) / "No skills published yet." | "From Unity Catalog" · "Added by you" / "No skills yet." |
| Upload / Git URL / UC name | Upload / GitHub URL / Catalog name |
| "Skill file (.zip with SKILL.md, or SKILL.md)" | "A .zip that contains SKILL.md, or a SKILL.md file" |
| Validate skill | Check skill |
| "PartyFact checks the files (SKILL.md, at most 1 MiB, no executables, links or hidden characters) and never runs them. You approve before anything is published." | "PartyFact checks the files and never runs them. Nothing is added until you approve it." |
| "Untrusted Skill — review every file before publishing; shown as…" | "Review every file before you approve. Shown as plain text." |
| Approve & publish | Approve |
| Waiting for approval / "Replaced by a newer version" | Waiting for your review / Replaced by a newer version |
| "Delete it from Unity Catalog; later worker runs will not get it" | "Remove this skill. Later runs won't have it." |
| Worker: ACTIVE / Pause Worker / Resume Worker | "Pause new runs" (a switch) |
| Suggest quarantined factory preference + its four fields | Removed |
| Confirm & Activate | Use this |
| Verbatim injected text | What the agent is told |
| Raw human signal | Where this came from |
| "Active — Global" / "Active — Factory" / Superseded | "All repos" / "<repo>" / Replaced |
| "No preferences recorded yet" | "Nothing learned yet." |
| "Get a desktop notification when a run needs you or the worker goes offline" | "Notify me when a run needs me" (a switch) |

---

## 7. Build order

### 7.1 Ground rules (D7, D8)

**Main is shippable at every merge.**

- New code goes in `frontend/src/api/`, `frontend/src/floor/` and `frontend/src/cell/`. Old files are not edited, with three additive exceptions: `routes.ts` and `Root.tsx` (the `floor` route), `styles.css` (new tokens only), and `eventScene.ts` / `EventDisplay.tsx` in S8 (a new mode beside the existing one).
- Every existing vitest and Playwright test keeps passing in S0 to S8. Old tests are retired only in S9, each replaced by a named new test.
- The Floor is reachable only at `#floor` until S9.

**Contract first.**

- The backend exports `shared/openapi.json` from Pydantic view models: `RunView`, `AgentView`, `ConnectionsView`, `ConversationView`, `ApprovalView` (and the small types they contain).
- `frontend/src/api/schema.gen.ts` is generated from it (`npm run api:gen`, a dev-only dependency) and committed. A vitest fails if it is stale.
- `frontend/src/api/client.ts` declares one interface, `PartyFactApi`. `api/http.ts` implements it with `fetch` (CSRF header, timeouts, SSE). `api/fake/` implements it in memory.
- **No Floor file calls `fetch` or names a URL.** A vitest greps `floor/` and `cell/` for `fetch(` and `/api/` and fails on a hit.
- The fake is selected only in development and test builds (`#floor?fake=<scenario>`), behind `import.meta.env.DEV` and a dynamic import, so it never ships.
- Paths are the backend's choice. The method names and the view fields below are binding.

**`PartyFactApi` (method names).**

```ts
interface PartyFactApi {
  // runs
  listRuns(q: { repo?: string; shippedCursor?: string }): Promise<RunsView>;
  getRun(runId: string): Promise<RunView>;
  streamRunEvents(runId: string, on: (e: RunEventView) => void,
                  end: (state: RunState | null) => void): () => void;   // returns unsubscribe
  cancelRun(runId: string): Promise<RunView>;
  retryRun(runId: string): Promise<RunView>;
  dismissRun(runId: string): Promise<RunView>;

  // approvals (native REST, never A2UI)
  listApprovals(): Promise<ApprovalView[]>;
  approve(approvalId: string, body?: { command_sha256?: string }): Promise<ApprovalView>;
  deny(approvalId: string, body?: { note?: string }): Promise<ApprovalView>;
  answer(approvalId: string, body: { text: string }): Promise<ApprovalView>;
  dismissApproval(approvalId: string): Promise<ApprovalView>;

  // connections
  getConnections(): Promise<ConnectionsView>;
  startDatabricksSignIn(): Promise<ConnectionsView>;
  confirmDatabricksSignIn(flowId: string, confirmationCode: string): Promise<ConnectionsView>;
  signOutDatabricks(): Promise<ConnectionsView>;
  startGitHub(): Promise<ConnectionsView>;
  cancelGitHub(flowId: string): Promise<ConnectionsView>;
  disconnectGitHub(): Promise<ConnectionsView>;

  // conversation (one per owner)
  getConversation(q?: { before?: string }): Promise<ConversationView>;
  sendTurn(text: string): Promise<{ turn_id: string }>;
  streamTurn(turnId: string, on: (t: TurnView) => void): () => void;

  // agent
  getAgent(): Promise<AgentView>;
  turnOnBuiltinSkills(): Promise<AgentView>;
  saveSkillsLocation(catalog: string): Promise<AgentView>;
  checkSkill(input: SkillInput): Promise<AgentView>;
  approveSkill(additionId: string): Promise<AgentView>;
  discardSkill(additionId: string): Promise<AgentView>;
  removeSkill(skillId: string): Promise<AgentView>;
  pauseRuns(): Promise<AgentView>;
  resumeRuns(): Promise<AgentView>;
  usePreference(preferenceId: string): Promise<AgentView>;
  removePreference(preferenceId: string): Promise<AgentView>;
}
```

Every method rejects with one error type, `ApiError { status: number; message: string; code: string | null }`, where `message` is already plain words the UI can show.

### 7.2 The view models: exact fields the FE needs

Timestamps are ISO 8601 strings in UTC. "Untrusted" marks text an agent or a repo can write; the FE renders it as text nodes only.

**`RunsView`**

| Field | Type | Used for |
|---|---|---|
| `runs` | `RunView[]` | Every run in Needs you, Working and Stopped, plus the newest page of Shipped; newest first |
| `repos` | `RepoSummary[]` | Chips and lane headers |
| `shipped_total` | `number` | The Shipped count |
| `shipped_cursor` | `string \| null` | "Show all": the next page of Shipped |

**`RepoSummary`**

| Field | Type | Used for |
|---|---|---|
| `repo` | `string` (`owner/name`) | Chip and lane title |
| `repo_url` | `string` | Lane header link |
| `needs_you` | `number` | Lane count; the chip's Lava dot |
| `working` | `number` | Lane count; chip count |
| `shipped` | `number` | Lane count |
| `last_event_at` | `string \| null` | Chip and lane order |

**`RunView`**

| Field | Type | Used for |
|---|---|---|
| `run_id` | `string` | Key, hash route, mono id |
| `seq` | `number` | The bay number; stable, rising per install |
| `repo` | `string` | Row text, filter, lane |
| `repo_url` | `string` | Link |
| `intent` | `string` (untrusted) | "What to check" |
| `title` | `string \| null` (untrusted) | Focused header, when the agent named the run |
| `track` | `"connected_isv" \| "mcpm" \| "built_on" \| "delta_sharing" \| null` | Focused header label |
| `agent` | `"claude" \| "codex"` | Line colour; focused header label |
| `state` | `RunState` | State mark and word |
| `stage` | `"queued" \| "sandbox" \| "working" \| "publishing" \| "shipped"` | The furthest station reached; where a stopped run's track ends |
| `queue_position` | `number \| null` | "Queued · 1st in line" |
| `attempt` | `number` | "2nd try" |
| `created_at` | `string` | Order |
| `started_at` | `string \| null` | Elapsed time |
| `ended_at` | `string \| null` | Shipped and Stopped times |
| `last_event_at` | `string \| null` | "4s ago"; the quiet state |
| `event_count` | `number` | Event ticks without opening the stream |
| `sandbox` | `{ name: string; state: "starting" \| "running" \| "deleted"; url: string \| null; deleted_at: string \| null } \| null` | The Sandbox link and its three honest states |
| `omni_session` | `{ state: "starting" \| "live" \| "ended"; url: string \| null; ended_at: string \| null } \| null` | The Omni session link |
| `trace_url` | `string \| null` | "Trace ↗" in the focused bay |
| `pr` | `{ url: string; number: number; state: "open" \| "merged" \| "closed" } \| null` | "PR #41 ↗"; the ship trigger |
| `needs_you` | `{ reason: "approval" \| "stopped" \| "sign_in"; approval_ids: string[] } \| null` | Lava state; the jump link; the Needs-you entry for a stopped run |
| `outcome` | `{ summary: string \| null; reason: string \| null }` (untrusted) | "Why it stopped" / "What it needs" |
| `guardrails` | `{ hook_denials_total: number; judge_blocked_total: number; judge_flagged_total: number; hook_denials: HookDenial[]; judge_flags: JudgeFlag[] }` | The guardrail line, the Cell's amber marks, `RunResults` |
| `evidence` | `EvidencePackData \| null` (today's shape in `RunResults.tsx`) | "Evidence ↓", PASS / WARN / FAIL, the file list |
| `can_cancel` | `boolean` | Shows Cancel |
| `can_retry` | `boolean` | Shows Try again |

`RunState` = `"queued" | "dispatched" | "running" | "publishing" | "awaiting_input" | "needs_human" | "paused_auth" | "in_review" | "done" | "failed" | "cancelled" | "closed_unmerged"`.

There is no `target`, no `factory_id`, no `issue_number` and no `ssh_command` (D4, and the factories decision).

**`RunEventView`** (the run stream)

| Field | Type | Used for |
|---|---|---|
| `seq` | `number` | Order, de-duplication |
| `at` | `string` | The time column |
| `kind` | `string` | The type column (`tool_call`, `tool_output`, …) |
| `text` | `string` (untrusted) | The text column |
| `guardrail` | `"hook_denied" \| "judge_blocked" \| "judge_flagged" \| null` | An amber row; the matching Cell mark |

**`ApprovalView`**

| Field | Type | Used for |
|---|---|---|
| `approval_id` | `string` | Key; binds the Floor card to the panel card |
| `kind` | `"run_proposal" \| "command" \| "tool_write" \| "question" \| "flagged_content"` | Which card |
| `status` | `"pending" \| "approved" \| "denied" \| "answered" \| "dismissed" \| "expired"` | Card or receipt |
| `created_at` | `string` | Order |
| `decided_at` | `string \| null` | The receipt time |
| `run_id` | `string \| null` | The jump to the bay; `null` for a proposal |
| `seq` | `number \| null` | The bay number on the card |
| `repo` | `string \| null` | Card text, filter, lane |
| `actions` | `("approve" \| "deny" \| "answer" \| "dismiss")[]` | Which native buttons to show |
| `requires_hold` | `boolean` | Use `HoldButton` |
| `agent_text` | `string \| null` (untrusted) | The agent's stated reason |
| `proposal` | `{ runs: { repo: string; intent: string; agent: "claude" \| "codex"; title: string \| null }[] } \| null` | `run_proposal` |
| `command` | `{ tool: string; command: string; command_sha256: string; approvable: boolean; not_approvable_reason: string \| null } \| null` | `command`; the browser re-hashes `command` and sends the hash |
| `tool_write` | `{ tool_name: string; arguments_preview: string } \| null` | `tool_write` |
| `question` | `{ text: string } \| null` (untrusted) | `question` |
| `flag` | `{ source: string \| null; probability: number \| null; blocked: boolean } \| null` | `flagged_content` |
| `receipt` | `string \| null` | The one-line receipt after a decision |

**`ConnectionsView`**

| Field | Type | Used for |
|---|---|---|
| `owner` | `{ user_name: string; display_name: string \| null }` | "Signed in as …" |
| `workspace_host` | `string` | The link allow-list |
| `allowed_link_hosts` | `string[]` | Hosts the FE may open: GitHub, the workspace, and the Omni session host |
| `dev_mode` | `boolean` | The "Dev mode" tag |
| `databricks.background` | `{ state: "off" \| "pending" \| "on" \| "expired" \| "unavailable"; expires_at: string \| null; unavailable_reason: string \| null }` | The Databricks dot, the status line, Next-line rules 2 and 5 |
| `databricks.flow` | `DeviceFlowView \| null` | The code steps |
| `github` | `{ state: "not_set_up" \| "disconnected" \| "pending" \| "connected"; login: string \| null; flow: DeviceFlowView \| null }` | The GitHub dot and column, Next-line rule 4 |
| `missing_tools` | `string[]` | "This install is missing git." |
| `ready_for_runs` | `boolean` | The Connect station |

**`DeviceFlowView`**

| Field | Type | Used for |
|---|---|---|
| `flow_id` | `string` | Confirm and cancel calls |
| `user_code` | `string` | The code to copy |
| `verification_uri` | `string` | "Open … ↗" |
| `expires_at` | `string` | "That sign-in expired. Start again." |
| `step` | `"show_code" \| "enter_confirmation" \| "waiting"` | Which step is live |
| `error` | `string \| null` | Inline error in plain words |

**`ConversationView`**

| Field | Type | Used for |
|---|---|---|
| `conversation_id` | `string` | Key |
| `turns` | `TurnView[]` | The newest page, oldest first |
| `older_cursor` | `string \| null` | Load older on scroll |
| `in_flight_turn_id` | `string \| null` | Resume a stream after a reload |

**`TurnView`**

| Field | Type | Used for |
|---|---|---|
| `turn_id` | `string` | Key; `streamTurn` |
| `role` | `"owner" \| "agent"` | Layout |
| `created_at` | `string` | Order; the day divider |
| `text` | `string \| null` | The owner's message |
| `surface` | `A2UIEnvelope \| null` | The agent's reply, rendered by `A2UISurface` |
| `status` | `"streaming" \| "done" \| "error"` | Caret, timer, error state |
| `activity` | `string \| null` | The step label while waiting ("Asking Genie") |
| `started_at` | `string \| null` | The elapsed timer |
| `error` | `string \| null` | "Couldn't finish that reply. Try again." |
| `approval_ids` | `string[]` | Native `ApprovalCard`s under the turn (D6) |
| `run_ids` | `string[]` | "Run 05 ↗" chips that focus the bay |

**`AgentView`**

| Field | Type | Used for |
|---|---|---|
| `agent` | `{ ready: boolean; not_ready_reason: string \| null }` | The composer's disabled state and its reason |
| `skills` | `SkillView[]` | The auto-listed skills |
| `builtin` | `{ state: "off" \| "turning_on" \| "on"; count: number; can_turn_on: boolean; blocked_reason: string \| null; destination: string \| null }` | The "Turn on built-in skills" box (D5) |
| `skills_location` | `{ catalog: string \| null; schema: string \| null; can_write: boolean; blocked_reason: string \| null }` | "Where skills are stored" |
| `pending_skills` | `SkillAdditionView[]` | The review step |
| `worker` | `{ paused: boolean; online: boolean \| null; last_seen_at: string \| null }` | The Work switch and line; Next-line rules 6 and 7 |
| `preferences` | `PreferenceView[]` | "What I've learned" |

**`SkillView`**

| Field | Type | Used for |
|---|---|---|
| `skill_id` | `string` | Key; remove |
| `name` | `string` (untrusted when `source` is `added`) | Row |
| `description` | `string` (same) | Row |
| `source` | `"builtin_databricks" \| "builtin_partner" \| "unity_catalog" \| "added"` | Grouping |
| `status` | `"in_use" \| "off" \| "failed"` | The status word |
| `status_reason` | `string \| null` | "Couldn't load: …" |
| `can_remove` | `boolean` | Shows ✕ |

**`SkillAdditionView`**

| Field | Type | Used for |
|---|---|---|
| `addition_id` | `string` | Approve, discard |
| `name`, `description` | `string` (untrusted) | The review header |
| `source_kind` | `"upload" \| "git" \| "uc"` | The source label |
| `source_ref` | `string` | Where it came from |
| `files` | `{ path: string; size: number }[]` | The file list |
| `skill_md` | `string` (untrusted) | Shown as plain text |
| `status` | `"pending" \| "failed"` | "Waiting for your review" or the failure |
| `status_reason` | `string \| null` | Why the check failed |

**`SkillInput`** = `{ source: "upload"; filename: string; content_base64: string } | { source: "git"; url: string } | { source: "uc"; name: string }`.

**`PreferenceView`**

| Field | Type | Used for |
|---|---|---|
| `preference_id` | `string` | Use, remove |
| `text` | `string` | "What the agent is told" |
| `origin` | `"learned" \| "suggested_in_chat" \| "added_by_you"` | The origin label |
| `origin_text` | `string \| null` | "Where this came from" |
| `scope_repo` | `string \| null` | "All repos" or the repo |
| `status` | `"suggested" \| "active" \| "replaced"` | Shows "Use this" |

**Backend gaps this contract exposes (found in the current code).**

- `/api/runs` returns `sandbox_name` (and `sandbox_id` on the detail route) but no Sandbox URL and no Omni session URL. The brief's item 6 cannot be honest until the backend supplies both.
- `isAllowedOpenUrl` allows only `github.com` and the workspace host. The Omni session host must be added (`allowed_link_hosts`).
- A run's repo, intent and agent are read from its factory today (`runsToEventModel.agentOf` reads the factory's `harness`). They must sit on the run. Cheapest path: keep the factory row as an invisible per-repo record that the chat command creates.
- Approvals are spread over four route families today (tickets, proposals, run approvals, MCP approvals). `ApprovalView` unifies them.
- The skills API lists what is published but not what the agent actually loads. `SkillView.status` must come from the agent's real skill set.
- Removing `open_factory_form` and `sync_factory_issues` from `shared/a2ui-catalog.json` needs the Python parity test updated in the same change (S9).

### 7.3 The fakes

`frontend/src/api/fake/` exports `createFakeApi(scenario, { now })`. It implements `PartyFactApi` in memory, is deterministic, and advances only when a test calls `fake.advance(ms)` or when a mutation is made. Every payload is typed with `satisfies` against the generated schema, and one vitest validates each scenario against `shared/openapi.json`.

| Scenario | State | Proves |
|---|---|---|
| `firstRun` | SSO only; GitHub disconnected; no conversation, no runs | The tutorial, the Connect station, the empty Floor |
| `connecting` | Both device flows mid-flight; `advance` completes or expires them | `DeviceCodeCard` steps, the confirmation step, expiry, the connection-made animation |
| `runsInFlight` | One repo; runs at queued, starting, working and publishing; `advance` emits events and moves states; links appear | Stations, ticks, quiet, link reveal and retire, the Cell |
| `needsApproval` | One of each approval kind, a stopped run, a non-approvable command | Every `ApprovalCard`, hold to allow, receipts, the Floor and panel staying in step |
| `prShipped` | A run that ships on `advance`; a long Shipped list with a cursor; one WARN and one FAIL pack | Ship, the ledger, paging, `RunResults` |
| `errors` | `listRuns` fails; a turn errors; approve returns "already decided"; the stream drops; built-in turn-on is blocked | Every error string, the Next line's rule 1, reconnecting |
| `multiRepo` | Three repos with mixed states (added for D1) | Chips, lanes, per-repo counts, the filter that cannot hide "needs you" |

### 7.4 Slices

S0 lands first and alone. S1 to S6 then run in parallel, each against the fakes. S7 and S8 follow. S9 closes. Each slice ends with real Chrome screenshots at `#floor`: 1440×900 and 390×844, light and dark.

| Slice | Scope | New vitest files | Playwright (real Chrome) |
|---|---|---|---|
| **S0 Contract, shell, tokens** | `shared/openapi.json` (backend), `api/` client and generator, `api/fake/` with all seven scenarios, `ApiProvider`, the `floor` route, `FloorShell`, `TopBar`, `useFloorRoute`, new tokens, `floor.css` skeleton, the dot grid | `api/schema.test.ts` (fresh), `api/fake/scenarios.test.ts`, `floor/noFetch.test.ts`, `floor/useFloorRoute.test.ts`, `floor/FloorShell.test.tsx`; additions to `routes.test.ts`, `Root.test.tsx`, `styles.test.ts` | New `tests/test_e2e_floor_cuj.py`: the shell renders at `#floor`; the old workstation still renders at `#workspace` |
| **S1 Runs surface** | `Floor`, `NextLine`, `RepoBar`, `RepoLane`, `Section`, `RunBay`, `StationTrack`, `StateMark`, `CellGlyph`, `RunLinks`, `RunDetail` (SVG Cell placeholder), `RunFeed`, `ShippedRow`, `StoppedList`, `useRuns`, `useRunEvents`; restyle `RunResults` | `Floor.test.tsx`, `Floor.groupByRepo.test.tsx`, `NextLine.test.tsx`, `RunBay.test.tsx`, `StationTrack.test.tsx`, `RunLinks.test.tsx`, `RunFeed.test.tsx`, `ShippedRow.test.tsx`, `useRuns.test.ts` | Floor CUJ: runs in flight; group by repo; filter; focus a bay |
| **S2 Agent panel** | `AgentPanel`, `TurnList`, `AgentComposer`, the four sizes, automatic stretch, streaming, load older, `useConversation`; `A2UISurface` `preferredWidth` | `AgentPanel.test.tsx`, `AgentPanel.stretch.test.tsx`, `TurnList.test.tsx`, `AgentComposer.test.tsx`, `useConversation.test.ts`; additions to `A2UISurface.test.tsx` | Floor CUJ: send a message; a wide table stretches the panel; phone bottom sheet |
| **S3 Connections** | `ConnectionsControl`, `ConnectionsPopover`, `DeviceCodeCard`, `useConnections` | `ConnectionsPopover.test.tsx`, `DeviceCodeCard.test.tsx`, `useConnections.test.ts` | Floor CUJ: both device flows, side by side and stacked |
| **S4 Needs you** | `NeedsYou`, `ApprovalCard` (all kinds), `HoldButton`, receipts, `useApprovals`; native cards under agent turns | `ApprovalCard.test.tsx` (one block per kind), `ApprovalCard.native.test.tsx` (no approval control inside `A2UISurface`; decisions call the API), `HoldButton.test.tsx`, `NeedsYou.test.tsx`, `useApprovals.test.ts` | Floor CUJ: approve a run; hold to allow; answer a question; deny |
| **S5 Agent sheet** | `AgentSheet`, `SkillList`, `AddSkill`, `SkillsLocation`, `WorkSwitch`, `LearnedList`, `useAgent` | `AgentSheet.test.tsx`, `SkillList.test.tsx` (built-in off, turning on, on, blocked with reason), `AddSkill.test.tsx`, `LearnedList.test.tsx`, `useAgent.test.ts` | Floor CUJ: turn on built-in skills; add and approve a skill; pause new runs |
| **S6 First run** | `FirstRun`, `useFirstRunStep`, `GuardrailsSheet`, the example prompts | `FirstRun.test.tsx` (each station against real state), `useFirstRunStep.test.ts`, `GuardrailsSheet.test.tsx` | Floor CUJ: the whole first session on the `firstRun` fake |
| **S7 Motion** | `motion/floorMotion.ts`: FLIP, station advance, ticks, link reveal, your turn, approve snap, ship, stretch, hand-off, counts; reduced-motion paths | `floorMotion.test.ts`; additions to `gsapMotion.test.ts`, `useMotion.test.tsx` | Floor CUJ under `prefers-reduced-motion`: every state reachable with no animation |
| **S8 The Cell** | `cell/runToCellModel.ts`, `cellScene` single-run mode (`progress`, `pulse()`, focus dolly), `Cell`, one shared WebGL context | `runToCellModel.test.ts`, `Cell.test.tsx`; additions to `EventDisplay.test.tsx`, `EventDisplaySvg.test.tsx`, `geometry.test.ts` (existing cases unchanged) | Floor CUJ: the Cell with WebGL, with WebGL disabled, and with the tab hidden |
| **S9 Flip and removal** | The bare URL opens the Floor; the legacy redirect map; delete the old screens (`App.tsx`, `home/*`, `components/*` that were replaced, `auth/`, `skills/`, `eventAdapters/`); move `eventDisplay` to `cell/`; move the `--pf-*` set to `:root`; drop the two factory actions from the A2UI catalog; extract `terminal/TerminalHost.tsx`; update `PRODUCT.md` and the Home/Launch spec | Rewrites of `routes.test.ts`, `Root.test.tsx`, `styles.test.ts`; see §7.5 for what is retired | Rewrites in §7.5 |

### 7.5 What S9 retires, and what replaces it

**vitest.**

| Retired in S9 | Replaced by (added earlier) |
|---|---|
| `App.test.tsx`, `App.dailyDriver.test.tsx`, `App.mobileNav.test.tsx`, `App.homeLink.test.tsx` | `FloorShell.test.tsx`, `useFloorRoute.test.ts` |
| `App.runTriage.test.tsx`, `App.delivery.test.tsx`, `App.liveRefresh.test.tsx`, `RunsPanel.test.tsx` | `Floor*.test.tsx`, `RunBay.test.tsx`, `RunFeed.test.tsx`, `ShippedRow.test.tsx`, `useRuns.test.ts` |
| `LiveEventStrip.test.tsx`, `runsToEventModel.test.ts` | `runToCellModel.test.ts`, `Cell.test.tsx` |
| `App.chatThreads.test.tsx`, `App.chatStarters.test.tsx`, `App.planHandoff.test.tsx`, `ChatStarterChips.test.tsx` | `AgentPanel*.test.tsx`, `useConversation.test.ts`, `FirstRun.test.tsx` |
| `App.secureCode.test.tsx`, `SecureCodeSignIn.test.tsx`, `SetupPanel.test.tsx`, `secureCodeClient.test.ts`, `installStatus.test.ts` | `ConnectionsPopover.test.tsx`, `DeviceCodeCard.test.tsx`, `useConnections.test.ts` |
| `App.agentApprovals.test.tsx`, `App.notifications.test.tsx`, the four `AttentionQueue*.test.tsx` | `ApprovalCard*.test.tsx`, `NeedsYou.test.tsx`, `useApprovals.test.ts` |
| `App.workerTruth.test.tsx`, `SkillsView.test.tsx`, `PreferencesPanel.test.tsx` | `AgentSheet.test.tsx`, `SkillList.test.tsx`, `AddSkill.test.tsx`, `LearnedList.test.tsx` |
| `App.gettingStarted.test.tsx`, `Home.test.tsx`, `Launch.test.tsx`, `PageShell.test.tsx`, `MotionSlot.test.tsx`, `homeStyles.test.ts`, `home/motion.test.tsx` | `FirstRun.test.tsx`, `GuardrailsSheet.test.tsx`, `floorMotion.test.ts` |
| `RunResults.test.tsx` | Rewritten in place (no `target`) |
| `fonts.test.ts`, `theme.test.ts`, `ThemeToggle.test.tsx`, `EventDisplay*.test.tsx`, `geometry.test.ts`, hooks tests | Kept; moved with their files |

**Terminal tests (D2): kept, not deleted.**

- `terminal/TerminalAuth.test.tsx`, `TerminalView.test.tsx`, `TerminalView.readiness.test.tsx` and `readiness.test.ts` keep running unchanged.
- `App.terminalAgents.test.tsx` and `App.terminalTruth.test.tsx` render the old `App`. In S9 they are re-pointed at `TerminalHost` and keep running.
- The three Playwright terminal CUJs (`test_e2e_terminal_agents_cuj.py`, `test_e2e_terminal_obo_cli_cuj.py`, `test_e2e_terminal_truthful_readiness_cuj.py`) are kept in the repo and skipped with one shared reason ("terminal hidden; Floorplan spec §3.4"), because no route reaches the terminal.

**Playwright.**

| Rewritten in S9 | Becomes |
|---|---|
| `test_e2e_playwright_cuj.py` | The full Floor CUJ against the real backend, with CSP and Postgres |
| `test_e2e_v1_loop_cuj_145.py` | **The first-session CUJ:** connect Databricks and GitHub → ask the agent to validate a repo → approve the run → watch it come alive (both links open) → step in for an approval → collect the pull request. Four screenshots per step (2 viewports × 2 themes) under `CODAF_CUJ_SCREENSHOT_DIR` |
| `test_e2e_secure_code_cuj_138.py` | The same states, driven through the Connections popover |
| `test_e2e_home_shell_147.py` | The bare URL opens the Floor; every legacy hash redirects |
| `test_e2e_floor_cuj.py` | Folded into the files above |

---

## 8. Risks, and what to cut first

### 8.1 Risks

| Risk | Why it matters | Mitigation |
|---|---|---|
| **The direction is unproven on screen** | No prototype was built | The S0 screenshot gate; S1 ships with the SVG Cell before any WebGL work |
| **The Sandbox and Omni session links do not exist in the API** | Item 6 of the brief depends on them | They are in the contract from S0. Until the backend fills them, the row says "Sandbox starting…" as plain text; it never shows a dead link |
| **The Sandbox is deleted when the run ends** | The Sandbox link dies with the run | "Sandbox deleted 14:02" as plain text; the Omni session link stays only if the session outlives the run |
| **One endless conversation** | An unbounded DOM and slow first paint | Load the newest page; fetch older on scroll; cap mounted turns and unmount the oldest |
| **Two UIs live side by side for nine slices** | Bundle size and drift | The Floor is a lazy chunk at `#floor`; the old UI is frozen (no feature work) until S9 |
| **The contract drifts from the backend** | Fakes pass while the real app breaks | The stale-schema test; each slice's Playwright step also runs once against the real backend before S9 |
| **The metaphor turns into a gimmick** | Cute labels would undo the plain-language work | The rule in §1: the metaphor is structural, never lexical. Review every new string against §6 |
| **Hold to allow blocks keyboard users** | An accessibility failure on a security control | The two-step fallback ships in the same slice (S4), and is the default under reduced motion |
| **Glass contrast** | Text over a translucent panel can fall under 4.5:1 | Alpha 0.94, a solid fallback, and the worst-case composite test in `styles.test.ts` |
| **FLIP across sections on a busy Floor** | Many simultaneous moves can drop frames | Coalescing (rule 6); skip FLIP when either end is off-screen; fall back to a fade above eight moving rows |
| **Deleting `App.tsx` loses the terminal's wiring** | D2 wants the terminal back later | `TerminalHost.tsx` is extracted first, with its two tests re-pointed, in the same change |
| **Repo lanes on a phone** | Many lanes make a long page | Lanes with nothing active start collapsed; the chips filter to one repo |

### 8.2 Cut order, if time or performance bites

Cut from the top. Each cut leaves a complete, honest product.

1. **The WebGL Cell.** Ship the SVG Cell only. Every state is still drawn.
2. **FLIP travel** (bay spawn, ship, composer hand-off). Use a fade plus the static outline.
3. **Automatic panel stretch.** Keep the manual ⤢ control and ⌘.
4. **Hold to allow.** Use the two-step confirm for everyone.
5. **Glass.** Use solid `--surface`.
6. **The Full panel size and its bay rail.** Keep Pill, Dock and Wide.
7. **The dot grid.**
8. **Group by repo lanes.** Keep the repo filter chips, which give most of the value.

**Never cut:** the Next line, the station track, the real Sandbox and Omni session links with their honest text states, the single Connections control, and native approval buttons. Those carry the "understand it in seconds" test and the security invariant.
