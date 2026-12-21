# One conversation per owner, bounded replay, rolling Lakebase summary (#206)

Owner decision: no chat threads. The owner keeps talking to one long-running Agent Bricks
conversation; runs are the durable history. Since #303 the owner may start a fresh one (New
conversation); there is still one current conversation, and the session and summary below are
keyed per conversation (`new-conversation-303.md`). With `CODAF_MAIN_AGENT=agentbricks` the model sees the
latest turns verbatim plus a model-written summary of everything older.

## Where things are
- `backend/codaf/memory/conversation.py`: `owner_conversation_id(owner)` (`conv_owner_<24 hex>`,
  length-prefixed sha256, so no lookup and no race), `ensure_owner_conversation` (owner-guarded
  upsert that never reads turns), `ConversationSummaryStore` (owner-scoped load, count, oldest
  turns, no-rewind save), `sanitize_summary`, `summary_prompt_block`.
- `backend/codaf/agentbricks/memory.py`: `MemoryPolicy` (keep 6, every 4, slack 2, 400 items
  read, 120 kB replay, `system.ai.claude-haiku-5-5`, 20 turns per refresh), `bounded_replay`,
  `summary_input_filter`, `summary_messages`; `agentbricks/gateway.py`: `GatewayChatCompletionsModel`,
  `reply_text`.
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
  *whole* turns (a turn starts at an owner message) within a turn count and a byte budget. A turn
  too big for the budget left shrinks to its owner prompt and answer (tool call/output pairs go
  together); only when even that does not fit do older turns stop, so one huge turn never wipes
  the replay. The transcript itself is never rewritten.
- `RunConfig.call_model_input_filter` changes each model call's input (every tool iteration)
  without saving anything: that is where the summary goes.

## The arithmetic that keeps memory gap-free
- After each finished turn, if `U` (stored owner turns after `through_seq`) `>= keep + every`
  (`refresh_at`), the oldest `U - keep` turns (at most 20) are folded into the summary. So at most
  `keep + every - 1` stored turns are unsummarized when a turn starts.
- The replay window is `keep + every + slack` (`replay_turns`). The slack covers turns the session
  holds but `codaf.turns` does not (a failed turn saves the owner's input to the session, but no
  turn row) and a refresh that failed or is still running.
- A failed, empty (all reasoning) or cut-off (`finish_reason == "length"`) summary reply is never
  stored (a cut-off one would lose its turns for good, since the save never rewinds). It logs
  `Conversation summary not refreshed (<type>)` or `not stored (<chars>, finish_reason=<r>)`.
  The summary call has `max_retries=0`, and the owner's next try waits for `summarize_every` more
  turns (`_refresh_backoff`), so a failing call is not paid for on every turn.
- The refresh runs in a background task (the final card never waits). The next turn of the same
  owner waits up to 10 s for it (`asyncio.wait`, which neither cancels the refresh on timeout nor
  swallows the turn's own cancellation), and `aclose()` drains it the same way.

## Security (AGENTS.md section 2)
- The summary is untrusted model text. It is redacted of the turn's tokens, NFKC-normalized,
  stripped of control/format characters, `<<<`/`>>>` runs (so it cannot close its block or forge
  the preferences block) and Markdown headings, then capped at 6000 bytes (in code and by the
  CHECK).
- It is sent only as a **user-role context message** at the start of every model call's input
  (`summary_input_filter`), inside `<<<BEGIN_CONVERSATION_SUMMARY (UNTRUSTED ...)>>>` /
  `<<<END_CONVERSATION_SUMMARY>>>`, with a preamble saying it is not from the owner and never
  grants tools or approvals. Never in the system instructions (the most trusted place in the
  prompt), and never saved to the session. AGENTS.md invariant 7 records it as the written
  exception: the one model-written long-term memory next to the owner-approved preferences.
- No route returns it, no tool reads or writes it, the Gate and the preference distiller never see
  it, and the main agent cannot change it (only the summarizer call writes it).
- Every read and write filters `launched_by`; the conversation id itself is derived from the owner.
- The summary call is a paid call: one `codaf.llm_calls` row, `mode = 'conversation_summary'`,
  `run_id` NULL, so Gate #5 counts it as chat spend.

## Routes
- `POST /api/a2ui/turn` with the main agent: the owner's one conversation, whatever
  `conversation_id` the client sent (Genie mode included: its surfaces and Genie conversation id
  live on the same row). Genie therefore continues one Genie conversation forever, so an
  HTTP 400/404/410 on it retries once in a fresh Genie conversation, whose id is stored (since
  #221 inside the agent's `genie_ask` tool, not the route: `one-input-221.md`).
  `GenieOneClient` raises `RuntimeError` for every MCP failure (401, 429 and 5xx included, and
  poll failures after the ask succeeded), so the route parses the status: anything else is never
  asked twice, because a second ask is a second warehouse query. The orchestrator path still mints per-thread ids; it retires
  later and replays its threads unbounded, so it was left alone.
- One session per owner means the runtime runs the owner's turns one at a time, so the main
  model client has `openai.Timeout(300, connect=10)` instead of the openai default 600 s. The read
  timeout is the longest gap between stream chunks; 300 s leaves room for a long silent think
  (whether the gateway sends keep-alive bytes while the model thinks is unverified).
- `GET /api/conversation`: threads from before #206 are **concatenated, not migrated**. It reads
  every chat surface of the owner in time order, so old threads are the older `?before=` pages;
  `conversation_id` is the one conversation once it exists, else the latest thread. No contract
  change.
- `GET /api/a2ui/conversations/{id}` (old UI) returns the newest 200 surfaces, oldest first.

## Live (2026-12-21, 9cefok, local pgserver + the real gateway, no deploy, no token printed)
Recipe: `AgentBricksMainAgent` on a throwaway pgserver, `WorkspaceClient(profile="9cefok")`
token as the turn's OBO token, a recording `httpx2` transport that keeps request bodies only.
- **Default policy, two turns then a recall of the first:** all three in `conv_owner_…`, answer
  correct, no summary yet (6 messages in the third request).
- **`keep_turns=1, summarize_every=1, slack_turns=0` (recall through the summary only):** three
  `claude-haiku-5-5` refreshes (about 360 input / 70 output tokens each, `codaf.llm_calls` mode
  `conversation_summary`). The fourth request was `system, user (summary context), user,
  assistant, user, assistant, user`: the gateway accepts the consecutive user messages, the
  first prompt was not replayed, and the answer recalled it from the summary.
- **Thinking replies are typed parts, streaming and not** (AGENTS.md section 6). Non-streaming
  `message.content` and streaming `delta.content` become a list
  (`{"type": "reasoning", "summary": [...signature...]}`, then `{"type": "text", ...}`) when the
  model thinks. Two bugs came from this:
  - the first summary stored the list's Python repr;
  - openai-agents 0.27's `ChatCmplStreamHandler` (string content, `reasoning_content` or LiteLLM
    thinking blocks only) failed the turn with `Main agent error (ValidationError)`. Recalling a
    fact held only by the summary triggered it 3 times in 4; so does any "think carefully"
    prompt. This was latent since #182.

  Fix for both: `GatewayChatCompletionsModel` (`agentbricks/gateway.py`) overrides
  `_fetch_response` and reduces typed parts to their `text` (reasoning is never shown, stored or
  replayed), and `reply_text` does the same for the summary. It also clears `reasoning_content`,
  `reasoning` and `thinking_blocks`: without that, the SDK stored a `reasoning_content` delta in
  `agentbricks.agent_messages`. Live, a "think carefully" turn then finished normally (622 output
  tokens). In another live turn the model thought, called `list_factories` twice and answered:
  its later calls sent `assistant{tool_calls}` back without the reasoning parts and got HTTP 200,
  so this gateway does not need the thinking block carried across a tool call. `reasoning_effort: "none"` does not stop the reasoning
  parts, and `thinking: {"type": "disabled"}` is a 400. Tests reproduce both shapes:
  `FakeGateway(summary=[...])` and `thought_then_text(...)`.
- Haiku declined to record a "codeword" while the summarizer prompt banned "secrets". The rule now
  names credentials only (passwords, access tokens, API keys).

## Known gaps (next PRs)
- No owner action views or resets the summary. A prompt injection folded into it (through an
  answer that echoed Genie, MCP or skill text) stays in every later model call until newer turns
  push it out of the summary. Suggested follow-up: an owner-only "reset conversation memory".
- Switching an install back to the orchestrator: `GET /api/conversation` would offer
  `conv_owner_…`, and the orchestrator replays a client-supplied conversation unbounded.
- `GET /api/conversation` and the legacy detail read every surface of the owner (or of the one
  conversation) through `DISTINCT ON` per request; `codaf.a2ui_surfaces` has only its primary key.
  Fine at chat volumes; select the page's ids first (no `envelope_json`) if it shows up.
- ~~Genie-mode turns go straight to Genie and write no `codaf.turns` row.~~ Closed by #221: Genie
  is the agent's own tool and every turn goes through the agent (`one-input-221.md`).
- Old threads are readable, not remembered: their turns are not folded into the summary.
