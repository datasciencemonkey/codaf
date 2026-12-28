---
description: The validation view and the view switch (#378). Which view shows, what each one may request, how the conversation survives a switch, and what tests must store.
---
# Two views in one shell (#378)

- **Which view:** `useViewMode(session.developerMode)`. The choice is in `pf-view`; only
  `/api/me` `developer_mode: true` makes "developer" possible. It is null until `/api/me` answers.
- **What is requested:** `useLiveSync` takes a list, or a function of the edition. FloorShell
  passes the function, so the first refresh reads `/api/me` alone, then only that view's slices.
  A new developer read goes in `own` in `DeveloperView` (#394), never beside `agent.slice`.
- **The developer hooks stay mounted** in the validation view (the agent panel needs their state in
  one place in the tree). Any timer or request a developer hook makes by itself needs a `paused`
  flag, as `useConnectionFlows` and `useFirstRun` have. `ValidationView.test.tsx` fails if an hour
  makes one request, after a GitHub sign-in was left polling.
- **Never move `<AgentPanel>` in the tree or give it a key by view:** it owns the conversation, its
  stream and the draft. The first-run hold draws nothing, which drops the draft, so an unread
  install does not hold a panel that was already on screen.
- **The address follows the view** (`#validations[/agent]`), replaced and not pushed. The developer
  route it replaced comes back on the switch. `useFloorRoute` also runs in FloorRoot, whose layout
  effect runs after the shell's: it must not rewrite an address the shell has already moved on.
- **Phones:** the switch is a second row of the bar, so `--bar-h` is 108 px there. Position under the
  bar with `--bar-h`, never 56 px.
- **Tests:** Vitest stores `pf-view = developer` before each test (`src/testSetup.ts`), as
  `developer_view` does in the browser. A mid-test `localStorage.clear()` loses it.
