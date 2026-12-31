---
description: The card "What your product does" (#568) - why it saves twice, what a press names, what a line without a tick means, what the page keeps in the tab, and what to know when you test it or change its words
---
# One card for what the product does (#568)

Code: `InterviewCard.tsx` and `useInterview.ts` in `frontend/src/validation/`; the fake server's side in
`frontend/src/api/fake/interview.fake.ts`. The rules of the server: [`interview-draft-issue-568.md`](interview-draft-issue-568.md).

- **The lines belong to a type, and only the server has them.** So the type is saved as soon as it is picked, and the rest with
  "Show the summary". Neither save counts for anything: only the press on the summary does.
- **A save goes on top of what another tab saved; a press never does.** `save` reads the card again after `card_changed` and
  repeats, because the partner reads the result before it counts. The press carries the digest of the card that was on screen
  when it began. A card counts as read once it was in sight for `ON_ITS_WAY_MS` on a visible page, as in the list of #567. So a double
  click on "Show the summary" accepts nothing.
- **The answer to a save can be a card with more in it than the fields had.** `body` in `Fields` is worked out for both cards, and what
  differs is marked "New" on the summary. The server cannot tell this: it only refuses or not.
- **A line without a tick is a no only the first time**, and only because the summary shows it once more. In "Change something" each
  line has its answer, and what nobody answered says "Not sure". Every line is sent, or an old choice would stay in the draft.
- **A line can have two fact ids** (Genie and Genie One). A no is sent for both, a yes for the first only: the other then comes
  back as a line of its own. So 26 questions are 25 lines.
- **What is typed is in `sessionStorage` under one key**, until the save succeeds. After that a marker stays until the press, so that
  the page can say that something is not accepted yet, and can tell that another tab, or a press whose reply was lost, stored it.
- **The server knows only which step it is, not what is on the card.** So the card sets `stepWords`, and the step's title and the chat's
  small card both show them. After a press the page scrolls to the step's title and not to the card's heading, or it would be under the bar.
- **The wait for "read" depends on the digest, not on the card:** the card is read again at every signal, mostly with nothing new.
- **A name with `TAKEN_OUT` in it cannot be accepted,** so the page offers no press for it. `serverWords.test.ts` compares the words with the server's.
- **An approval ends with the press. For a new User-Agent alone it can end:** the text is not in the package, but what the logs show is,
  and that counts only for the User-Agent that was searched for (`_is_current` in `status.py`). When the new one is found the same way,
  the approval stands. So the note says "can end" then.
- **jsdom keeps the focus on a button that is off; a browser does not.** A test of where the focus goes has to blur it by hand.
- **`ACCEPT` and `ACCEPT_TEXTS` are the only places with the button's words.** Only a press that makes a script promises one.
- **The words of the lines are in the fake too.** `serverWords.test.ts` compares them with `interview_words.py`.
- **In a test, wait for an element before `act()`, not inside it:** `await findBy…` in `act` never sees the next render.
- **In Chrome, do not `check(force=True)` right after the card opens:** it scrolls to its heading, and a forced press does not wait for that.
