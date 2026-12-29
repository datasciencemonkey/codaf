---
description: Many demo points confirmed with one press (#532) - what the press covers, what taking it back does to the comparison, where the points of a removed clip are, and which words the app may take as a yes
---
# Confirm the rest (#532)

Code: `answer_points`, `need_own_look` and `clip_withdrawn` in `backend/codaf/validation/record.py`; `TheRest` and `TakeBack` in
`frontend/src/validation/Points.tsx`; `groupMarks` in `DemoPlayer.tsx`; `WORDS` in `questions.ts`.

- **The page names the points, and the server saves all of them or none** (`PUT /points`). One that was answered meanwhile, or is
  gone, refuses the whole change. One call for each point would replace a "No" from another tab with a yes, because
  `update_point` changes an answer that is there. A point of a removed clip is refused too.
- **A point where a token was seen is never in it** (`own_look`): in its own text, or in another point of the same second. The
  comparison's answers are not looked at for this, because they come later. The package looks at everything (#510).
- **Taking it back makes the points unanswered again**, never those of a removed clip, so the reader's text is no longer copied beside them. What was reworded or
  left out since then stays. The record does not say which points were confirmed together, so the server takes back any that is named
  and confirmed as it was read. Only the page keeps to its last press. The comparison of the clip that has not started is cancelled. One that runs ends, and its answers
  count again if the same points are confirmed.
- **The way back is no part of the step**, because the step moves on. It goes with a reload, a new check, a send, or when none of
  the points stands as it was confirmed. Beside a package it is below it, because there is no room above Approve (#512).
- **Whether a clip is gone has one function**, for the page and the package. In the next check such a point has no file, so do
  not look at `files` alone. Never hand such a function an empty list for "does not matter": it reads that as "no clip is here". In a first
  version, taking back made the points of a removed clip unanswered that way. `answered` tells a "no" from a point that nobody answered.
- **A bare word is no yes** (`WORDS`). "User-Agent", "lineage", "the page loads" and "staging" each kept a must-have on the list.
  A pattern that is too narrow only asks the question. What a product is ("is a data catalog") can be said of another product, so those questions are always asked.
  A new pattern needs a sentence each way in `models.test.ts`. "table", "catalog"
  and "sign in" are still taken as they are.
- **To see it:** `npm run dev:fake`, then `#validations/fortyPoints?fake=validationWaits`.
