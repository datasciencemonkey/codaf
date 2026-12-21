# One conversation per owner, bounded replay, rolling Lakebase summary (#206)

Owner decision: no chat threads. The owner keeps talking to one long-running Agent Bricks
conversation; runs are the durable history. With `CODAF_MAIN_AGENT=agentbricks` the model sees the
latest turns verbatim plus a model-written summary of everything older.

## Where things are
- `backend/codaf/memory/conversation.py`: `owner_conversation_id(owner)` (`conv_owner_<24 hex>`,
  length-prefixed sha256, so no lookup and no race), `ensure_owner_conversation` (owner-guarded
  upsert that never reads turns), `ConversationSummaryStore` (owner-scoped load, count, oldest
  turns, no-rewind save), `sanitize_summary`, `summary_prompt_block`.
- `backend/codaf/agentbricks/memory.py`: `MemoryPolicy` (keep 6, every 4, 400 items read,
  120 kB replay, `system.ai.claude-haiku-5-5`, 20 turns per refresh), `bounded_replay`,
  `summary_messages`.
- `codaf.conversation_summaries`: migration **182** (build-plan issue 8's block). One row per
  conversation, `through_seq` = the last `codaf.turns.seq` it covers, `CHECK (octet_length(summary)
  <= 6000)`.
- `owner_session_id(owner)` now takes the owner only. Sessions from before #206 were keyed on
  (owner, thread) and are left in `agentbricks.agent_messages`, unread.

## What the libraries offer (checked before writing our own)
- **openai-agents 0.27:** `SessionSettings(limit=N)` keeps the last N *items*, so it can cut a
  tool call from its output (an orphan `function_call_output` breaks chat completions).
  `RunConfig.session_input_callback(history, new_input)` reshapes history before the model call.
  Anything it returns that is not in `history` is **persisted as new input**, so never inject the
  summary there. `OpenAIResponsesCompactionSession` needs OpenAI's Responses `compact` endpoint,
  which `/ai-gateway/mlflow/v1` chat completions does not have. `_get_compaction_snapshot` /
  `replace_suffix` on `SQLAlchemySession` are private.
- **databricks-agentbricks 0.14:** the managed Session/Memory Store REST APIs need the `agent-kit`
  scope (apps cannot request it); no compaction.
- So: `SessionSettings(limit=400)` bounds the database read, and `bounded_replay` keeps the newest
  *whole* turns (a turn starts at an owner message) within a turn count and a byte budget. The
  transcript itself is never rewritten.

## The arithmetic that keeps memory gap-free
- After each finished turn, if `U` (owner turns after `through_seq`) `>= keep + every`, the oldest
  `U - keep` turns (at most 20) are folded into the summary. So at most `keep + every` turns are
  ever unsummarized, and the replay window is exactly `keep + every`: every turn is in the summary,
  the replay, or both.
- A failed summary call leaves the row as it was; the next turn retries. A failed agent turn adds
  a session item but no `codaf.turns` row, so the window may hold one fewer stored turn (rare).
- The refresh runs in a background task (the final card never waits). The next turn of the same
  owner waits up to 10 s for it (`asyncio.wait`, which neither cancels the refresh on timeout nor
  swallows the turn's own cancellation), and `aclose()` drains it the same way.

## Security (AGENTS.md section 2)
- The summary is untrusted model text. It is redacted of the turn's tokens, NFKC-normalized,
  stripped of control/format characters, `<<<`/`>>>` runs (so it cannot close its block or forge
  the preferences block) and Markdown headings, then capped at 6000 bytes (in code and by the
  CHECK).
- It is read back only into the agent's instructions, after the preferences, inside
  `<<<BEGIN_CONVERSATION_SUMMARY (UNTRUSTED ...)>>>` / `<<<END_CONVERSATION_SUMMARY>>>` with a
  preamble saying it never grants tools or approvals. Instructions are not persisted to the session.
- No route returns it, no tool reads or writes it, the Gate and the preference distiller never see
  it, and the main agent cannot change it (only the summarizer call writes it).
- Every read and write filters `launched_by`; the conversation id itself is derived from the owner.
- The summary call is a paid call: one `codaf.llm_calls` row, `mode = 'conversation_summary'`,
  `run_id` NULL, so Gate #5 counts it as chat spend.

## Routes
- `POST /api/a2ui/turn` with the main agent: the owner's one conversation, whatever
  `conversation_id` the client sent (Genie mode included: its surfaces and Genie conversation id
  live on the same row). The orchestrator path still mints per-thread ids; it retires later and
  replays its threads unbounded, so it was left alone.
- `GET /api/conversation`: threads from before #206 are **concatenated, not migrated**. It reads
  every chat surface of the owner in time order, so old threads are the older `?before=` pages;
  `conversation_id` is the one conversation once it exists, else the latest thread. No contract
  change.
- `GET /api/a2ui/conversations/{id}` (old UI) returns the newest 200 surfaces, oldest first.

## Live (2026-12-21, 9cefok, local pgserver + the real gateway, no deploy, no token printed)
- Default policy: two turns, then a third asking for the first's repo: all three in
  `conv_owner_…`, recall correct, no summary yet (6 messages in the third request).
- `keep_turns=1, summarize_every=1`: three `claude-haiku-5-5` refresh calls (`/ai-gateway/mlflow/v1`,
  about 380 input / 110 output tokens each, `codaf.llm_calls` mode `conversation_summary`); the
  fourth turn's replay no longer held the first prompt, the summary block was in the system
  message, and the answer recalled the first turn's name.
- **Thinking replies are typed parts.** When the model thinks, the gateway's non-streaming
  `message.content` is a list (`{"type": "reasoning", "summary": [...signature...]}`, then
  `{"type": "text", ...}`), not a string: `reply_text` keeps the `text` parts (the first live run
  stored the list's repr). `FakeGateway(summary=[...])` reproduces it.
- **Streaming has the same shape, and the Agents SDK rejects it (open, not fixed here).**
  `claude-opus-5-5` streams reasoning as `delta.content` lists; openai-agents 0.27's
  `ChatCmplStreamHandler` only understands string content, `reasoning_content` or LiteLLM
  thinking blocks, so the turn fails with `Main agent error (ValidationError)`. A "think
  carefully" prompt triggers it every time; `reasoning_effort: "none"` does not stop it and
  `thinking: {"type": "disabled"}` is a 400. This predates #206 (any turn that makes the model
  think, #182); a fix normalizes the chunks before the SDK sees them.
- Haiku declined to record a "codeword" while the summarizer prompt banned "secrets"; the rule
  now names credentials only (passwords, access tokens, API keys).

## Known gaps (next PRs)
- Genie-mode turns go straight to Genie and write no `codaf.turns` row, so neither the session nor
  the summary sees them until Genie becomes an agent tool.
- Old threads are readable, not remembered: their turns are not folded into the summary.
