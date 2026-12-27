# Floorplan S4: Needs you, ApprovalCard, HoldButton, receipts (#212)

Spec §2.8, §4.2 #8 to #11, §6.7 of `docs/superpowers/specs/2026-12-20-partyfact-floorplan-design.md`.
Builds on `floorplan-s0-201.md` (the api boundary, the fakes) and `approve-resume-191.md` (why a
command approval is a browser-side re-hash).

## Where things are
- `frontend/src/state/approvalDecisions.ts`: `decide(api, csrf, action)`, the one place a decision
  becomes a write. Approve, deny and answer go through the existing write modules (`api.runs`,
  `api.attention`); there are no new routes. It never rejects: a failure comes back as plain words.
- `frontend/src/state/useApprovals.ts`: the approvals view plus `decide` and the session's
  `receipts`. `pending` leaves out anything decided in this tab.
- `frontend/src/floor/ApprovalCard.tsx`: `ApprovalCard` for every `ApprovalView.kind`, plus
  `StoppedRunCard` (a `RunView` whose `needs_you.reason` is `stopped`) and `AgentText`.
- `frontend/src/components/HoldButton.tsx`, `NeedsYou.tsx`, `approvalText.ts` (titles, receipt
  words, `revealHidden`, `allowedHref`, `cardAnchorId`) and `needsYou.styles.css`.
- `floorModel.waiting` is now a list of keys (approval ids and `stopped:<run_id>`), and
  `floorModel.stoppedAsks` lists the stopped runs. S0's `WaitingRow` and its CSS are gone.

## Binding a decision to what the card showed
- **The card hands `decide` the very `ApprovalView` it rendered.** The request is built from that
  object only, never from a fresh lookup by id. A newer poll re-renders the card first, so a
  click always acts on what is on screen.
- **command**: the browser hashes `command.command` (exactly the `<pre>` text; the `$` prompt
  is a separate `aria-hidden` element) with `crypto.subtle`, compares the hash with
  `command_sha256`, and sends nothing if they differ. Text outside printable ASCII, `\n` and `\t`
  is never sent for approval, whatever the view says. This is the server's `_SHOWABLE_RE`, kept
  in the browser as defence in depth.
- **run_proposal**: `ProposedRun` already has `issue_number`, `body_hash`, `paths` and
  `depends_on`, so `api.attention.approveProposal` takes them directly. Its ticket parameter was
  widened to `ProposalTicketBinding` (a `Pick` of the legacy type). Approval is refused while
  `unknown_issues` is non-empty.
- **tool_write**: this echoes `arguments_sha256` and `mcp_service`. There is no service for a
  write queued before #184, so there is no approval. The browser does **not** re-hash
  `arguments_preview`. The server's hash is `canonical_tool_hash`, sha256 over
  `json.dumps({"tool", "arguments"}, sort_keys, separators=(",", ":"))`, and the preview is
  `json.dumps(args, indent=2, sort_keys)` after a JSONB round trip. Re-deriving one from the other
  in JS is exact only while both formats stay as they are. #220 documents both in the contract
  (`ApprovalToolWrite`), including when a browser re-hash can be exact (`floorplan-asks-220.md`).
- **The HoldButton is keyed by `command_sha256`.** A hold or an armed "Confirm allow" on one text
  can never confirm a different one: a new text remounts the button.
- **bundle_sha256** (a skill addition) is not an `ApprovalView`: it belongs to the Agent sheet
  (S5).

## HoldButton: hold is never the only path
- The pointer path: `pointerdown` starts a timer of `ms` (600), and the CSS ring draws from
  `data-holding` over the same time (the `--hold-ms` custom property). `pointerup`,
  `pointerleave`, `pointercancel` and blur all release it.
- **Every click that does not end a completed hold is the two-step path.** The first click arms
  "Confirm allow"; the next one confirms. This covers the keyboard (a click with `detail` 0),
  assistive tech, voice control, a quick mouse click, and reduced motion (under reduced motion
  the label is "Allow" and holds do nothing).
- Guards:
  - the second click of a double click (`detail` 2) never confirms;
  - an auto-repeated Enter (`keydown` with `repeat`) is `preventDefault`ed, so it is not a
    second press;
  - Escape, blur, or a `pointerdown` anywhere else (Safari never blurs a clicked button) steps
    back from the armed state.
- **The click after a completed hold must be swallowed.** The confirm disables the button (busy),
  and a disabled button gets no click event, so the "held through" flag is cleared on a 0 ms
  timer after `pointerup`. Without that, the next keyboard press after an error was eaten.
- A live region in the button says "Press again to confirm." when it is armed.
- Do not prefix CSS custom properties with `fp-` (`--fp-hold-ms`). The `styles.test.ts` fp-class
  scan reads `\bfp-[a-z0-9-]+` and counts it as an unstyled class.

## Receipts
- Since #236 receipts also come from the view's decided items and a lookup by id (`floorplan-followups-236.md`).
- `/api/approvals` listed pending items only. The receipt is kept in `useApprovals` state, and
  only after a successful write reply. Since #220 the list also carries the owner's decisions of
  the last 24 h (status, `decided_at`, `receipt`), `GET /api/approvals/{approval_id}` looks one up,
  and an answered question is no longer pending (`floorplan-asks-220.md`).
- **An answered question stays listed.** `_question_approvals` lists every `awaiting_input` run
  with no request rows, and the run stays `awaiting_input` until the worker's
  `resume_answered_runs`. A second answer gets 409 "already answered". So a receipt also keeps its
  approval out of `pending` (and out of the Next-line count) while the server still lists it.
  It shows for 10 minutes after the server drops it.
- The fake now behaves the same way. `/input` keeps the run `awaiting_input` and listed until
  `advance()`, and answers a second time with 409. A run whose blocked calls are all decided asks
  no question, and only the latest attempt of a ticket is "stopped".
- On a successful decision, focus moves to the receipt (`tabIndex=-1`) if it was inside the card,
  and a live region that already existed says "Allowed: …".

## Rendering agent-written text
- Every agent-written string is a React text node: no `dangerouslySetInnerHTML`, Markdown or
  links. Links are built only from trusted fields (`issue_url`, through `allowedHref` and
  `allowed_link_hosts`).
- `revealHidden` shows bidi controls, zero-width characters, C0/C1 controls and similar as
  `U+XXXX` chips. It skips emoji variation selectors, which are legitimate text. A command that is
  not showable is revealed strictly (everything outside printable ASCII). `pre` turns ligatures
  off (`font-variant-ligatures: none`), so `--` or `->` never render as a glyph.
- **Writing invisible characters in source.** The Write tool and zsh heredocs turn a literal
  `\uXXXX` escape into the real character, and `\u0000` survives only by accident. Use code-point
  ranges (`HIDDEN_RANGES`) or `String.fromCodePoint(0x202e)`, then scan the files for non-ASCII
  characters before committing.

## Styling pitfalls
- **CSS order between slices.** `needsYou.styles.css` is imported by `NeedsYou.tsx`, which
  `FloorShell` imports before `./floor.css`. So floor.css's `.fp-shell :where(button)` reset
  (`padding: 0` at (0,1,0)) is injected later and wins at equal specificity. Scope button skins
  one level, for example `.fp-card .fp-card-primary` or `.fp-hold-wrap > .fp-hold`.
- **Slice sheets must be named `floor/<area>.styles.css`.** vitest reads only files matching
  `/styles\.css/` (or the listed `floor.css`). The fp-class test now also counts every
  `./floor/*.styles.css`.
- **A pill ring needs explicit radii.** On an SVG `<rect>`, `rx="999"` clamps both radii and gives
  an ellipse. Set `rx` and `ry` as CSS properties (20 px on desktop, 26 px for the 44 px phone
  button). The rect is sized with CSS `width`/`height: calc(100% - 2px)`. Use `pathLength="1"`
  with `stroke-dasharray: 1`, and move `stroke-dashoffset` from 1 to 0.
- **The allow control is ink, not Lava.** Lava is the Next line's action alone. `--turn` only
  pings the waiting mark once, for 2 s after a card first appears after the first read. Reduced
  motion drops the ping and the receipt's snap.

## Tests
- vitest (27 new): `HoldButton.test.tsx` (5), `state/approvalDecisions.test.ts` (11),
  `ApprovalCard.test.tsx` (9: one per kind, the failure path, hostile text),
  `NeedsYou.test.tsx` (2). The `FloorShell` test lost the S0 waiting-row assertions.
- "No approval control inside A2UISurface" is already covered by `A2UISurface.test.tsx`
  (a privileged `approve_ticket` button never calls `onAction`). It is not asserted again.
- **The CUJ** is `test_floor_needs_you_decisions_in_real_chrome` in `tests/test_e2e_floor_cuj.py`.
  The server boot is shared (`_live_floor`, `_open_page`, `_Seen`). It seeds a proposal, an
  allowable and a never-allowable blocked call, and a question. It then:
  - approves the run;
  - holds to allow (`mouse.down`, 800 ms, `mouse.up`);
  - answers the question;
  - denies with a note.

  Finally it checks the database: the intake is `approved`, the ticket's run is `queued`, the
  calls are `approved:` and `rejected:not this one`, and the `codaf.messages` body is the answer.
  `rm -rf /tmp/<scratch>` passes `assess`, while `databricks apps …` never does.
- The hold capture: take a `page.screenshot(clip=…)` while the pointer is still down. An element
  screenshot may scroll, which moves the button out from under the pointer, so `pointerleave`
  releases the hold.

## Review (un-anchored reviewer: "approve with nits", nothing blocking)
All five minor findings were fixed:
- **A hold kept running after the button was disabled.** A second finger tapping Deny during a
  hold sent Deny and then, 600 ms later, Approve. The timer's closure also read a stale `busy`.
  The fix has two parts:
  - `HoldButton` ends the hold and the armed step whenever it turns inactive;
  - `useDecision` keeps one decision in flight per card with a ref, not render state, and
    always settles (`try/finally`).
- **Some agent-written strings skipped `revealHidden`**: proposal paths (what the approval binds
  to), the tool name and service, the flag source, and receipt subjects. They now go through
  `AgentText`. A receipt says "(agent-written text)" to assistive tech, because one line has no
  room for the tag.
- **`HIDDEN_RANGES` gained more invisible code points**: U+034F, U+17B4–U+17B5, U+2028–U+2029,
  U+FFF9–U+FFFB and the tag characters U+E0000–U+E007F.
- **No Web Crypto** (a non-secure context) now gets its own words instead of "This changed…",
  and `plan()` runs inside the `try`, so `decide` really never rejects.
- **The fake's resume now matches `resume_answered_runs`**: the answered run becomes `done`, and
  attempt+1 is queued.

The reviewer also noted a design point: a quick mouse click arms the two-step as well, so the
hold is optional for mouse users too. That is deliberate (hold is never the only path), and the
spec's cut list allows the two-step for everyone.
