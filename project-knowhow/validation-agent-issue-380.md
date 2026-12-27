---
description: The agent and the validation (#380) - how the current state gets into every turn, why the agent cannot change the record, and what to do when you add a tool, a word or a field to it.
---
# The agent and the validation (#380)

Code: `backend/codaf/validation/agent_state.py` (what it is told), `agent_tools.py`, `part.py`, `prompt.py`. The hook is `AgentPart.turn_context` in `part.py`. Tests: `tests/test_validation_agent_w12.py`.

- **`turn_context` runs before the model on every turn.** Core waits 5 s, marks the text as untrusted, caps it and sends it beside the conversation summary. It is never stored, so an old state is never replayed. If it fails, the model is told that the state is unknown.
- **The database holds the "read only" rule.** `read_state` runs in a READ ONLY transaction, so a write added there by mistake fails. Keep every read of the record behind it. The only other thing a tool can do is `runner.kick`, which carries no content.
- **"New since the last message" is a set of work ids in memory**, updated only when a turn got its answer. Times would miss a row whose transaction began before the read and committed after it. After a restart the newest stored turn, less five minutes, stands in for it.
- **A part's agent is built before the app exists.** `ValidationRuntime.attach` remembers the app by its pool, and the agent looks up `app.state.validation_runner` on each turn. Without a runner, the state says that nothing is running, and replaces the "being checked" next steps.
- **The stage and next step come from `stage_and_next_step`**, as on the screens. Do not work them out again for the agent.
- **A new text field from a partner, a file or a model goes through `untrusted()`**, and every list may be shortened by `_fit`: put the entries that matter first.
- **The developer app keeps its own instructions**, which do not name these tools. So the rules are in the tool descriptions too. With no validation, its turn is exactly what it was.
- **A chat card can only link to an https address.** A place in the app needs its whole address (`Settings.app_host`), and it opens in a new tab.
- **Shorten a page before it is delimited.** `lookup_guidance(max_bytes=...)` keeps the start and the parts about the `#part` and the question, and counts bytes as JSON in ASCII, where one emoji takes 12.
