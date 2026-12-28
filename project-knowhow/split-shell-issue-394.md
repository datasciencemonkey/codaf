---
description: The shared shell and the developer screens' own chunk (#394). How DeveloperView gives the shell its pieces, why stylesheets break a split unseen, and how a failed chunk is retried.
---
# The shell without the developer screens (#394)

- **Where things are:** `floor/FloorShell.tsx` is the shell. `floor/DeveloperView.tsx` holds all developer
  state and draws nothing: it puts a `DeveloperPart` in a store after each render, and the shell's pieces
  draw it through `FromDeveloper`. A new developer control in the shell is a new field there.
- **Why a store, not a wrapper:** the chunk arrives late. Wrapping the shell in it then would move
  `<AgentPanel>` in the tree and drop the draft and the stream. Passing the part up as shell state would loop:
  the shell's render draws `DeveloperView` again. Only `FromDeveloper` listens, and it is not above it.
- **`editions.ts` is the one file that names both parts**, and it must use `import()` for the developer one.
- **A split changes which stylesheets are on the page.** Shared marks had rules in developer sheets
  (`fp-mark-ping`, `fp-hidden-char`): without those sheets the ring round a waiting mark would show at
  rest. `boundary.test.ts` fails on a shared class that only a developer sheet has. It cannot see a class that both have.
- **Order changes too:** developer sheets now come after every shared one. To check, build both versions with the
  fake (`NODE_ENV=development npx vite build --mode fake`) and compare each element's computed style in Chrome.
  The Vite dev server has another order, so it proves nothing here.
- **A failed chunk can be asked for again in Chrome, but Vite asks for its stylesheet only once.** `lazyPart.ts`
  notes a `<link>` that failed and asks for it first, or the retry would draw the screens with no styles.
  `link.sheet` does not tell: Chrome gives a failed link a sheet as well.
- **Tests:** `testSetup.ts` loads the chunk before a test that draws the shell. The wait and the
  failure are in `developerScreens.test.tsx` and `lazyPart.test.ts`.
- **On Home's stage** (`.fp-home`) a page has no column of its own, and the docked panel covers its right side.
