---
description: The agent and the validation (#380) - how the current state gets into every turn, why the agent cannot change the record, and what to do when you add a tool, a word or a field to it.
---
# The agent and the validation (#380)

Code: `backend/codaf/validation/agent_state.py` (what it is told), `agent_tools.py`, `part.py`, `prompt.py`. The hook is `AgentPart.turn_context` in `part.py`. Tests: `tests/test_validation_agent_w12.py`.

- **`turn_context` runs when the turn starts, not when it arrives.** An owner's turns run one at a time, so a turn may wait behind another, and what was read on arrival would be old. Core reads once per turn, waits 5 s for all parts together, marks the text as untrusted, caps it and sends it beside the conversation summary. It is never stored, so an old state is never replayed. If it fails, the model is told that the state is unknown. A part can prevent that with `notes["quiet_if_unread"]`: the developer app does until a read has found a validation, so after a restart its first failed read is silent too.
- **The database holds the "read only" rule.** `read_state` runs in a READ ONLY transaction, so a write added there by mistake fails. Keep every read of the record behind it. The only other things a tool can do are `runner.kick`, which carries no content, and `note_product`, which writes the draft of the interview ([`agent-talk-issue-568.md`](agent-talk-issue-568.md)).
- **"New since the last message" is a set of work ids in memory**, updated only when a turn got its answer, and only with the rows that were in the text the model got. A row that `_fit` or the ten-row limit left out, or that is only counted (another validation), stays news until it is told. A turn that waited can repeat the news of the turn just before it: twice is better than never. Times would miss a row whose transaction began before the read and committed after it. After a restart the newest stored turn, less five minutes, stands in for it, so a row left out before the restart is not told again.
- **A part's agent is built before the app exists.** `ValidationRuntime.attach` remembers the app by its pool, and the agent looks up `app.state.validation_runner` on each turn. Without a runner, the state says that nothing is running, and replaces the "being checked" next steps.
- **The stage and next step come from `stage_and_next_step`**, as on the screens. Do not work them out again for the agent.
- **A new text field from a partner, a file or a model goes through `untrusted()`**, and every list may be shortened by `_fit`: put the entries that matter first.
- **The developer app keeps its own instructions**, which do not name these tools. So the rules are in the tool descriptions too. With no validation, its turn is exactly what it was.
- **A name in the final card goes through `_named`**: quoted, after words that say whose it is. The A2UI catalog has no component for text that the app did not write.
- **A chat card can only link to an https address.** A place in the app needs its whole address (`Settings.app_host`), and it opens in a new tab.
- **Shorten a page before it is delimited.** `lookup_guidance(max_bytes=...)` keeps the start and the parts about the `#part` and the question, and counts bytes as JSON in ASCII, where one emoji takes 12.
