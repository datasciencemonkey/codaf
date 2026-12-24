# "via MCP": where a message or run proposal came in (#346, backend)

Follow-up to #344 ([`mcp-server-344.md`](mcp-server-344.md)). A worker message (#314) or a run
proposal (`dispatch_run`) sent through `/mcp` used to be recorded exactly like the owner's own,
because the MCP client sends the owner's bearer. Now each one records the route it came in on.

**A route, not proof of who acted** (review). `app` means "PartyFact's own routes", not "the
owner, verified": a holder of the owner's bearer can also call those (it can read `/api/me`'s
CSRF token and set the app's `Origin`; AGENTS.md §2.2). So `mcp` is the signal to show, and the
UI never presents `app` or null as owner-verified.

## What is recorded
- **Migration 195** (`message_and_proposal_via`, in the open-chat block after 194). It adds
  `via` (`app` | `mcp`) and `mcp_client` to `codaf.worker_messages` and `codaf.intake`. A named
  CHECK allows `mcp_client` only with `via = 'mcp'`, at 1 to 64 characters.
- **NULL means "recorded before 195".** Messages and proposals sent through `/mcp` between #344
  and this migration can't be told apart from the owner's own, so nothing is backfilled. A
  proposal with a `turn_id` must have come from the chat agent, but it stays NULL too: filling
  in only the rows we can infer would make NULL mean two things.
- **Who sets it.** The app paths pass `via="app"`: the `POST /api/runs/{id}/messages` route and
  the chat agent's `dispatch_run` call. The MCP tools pass `via="mcp"` with the client's name:
  `start_run` calls `dispatch_run(via="mcp", mcp_client=…)` and `message_worker` calls
  `post_worker_message(via="mcp", …)`. `dispatch_run`, `post_worker_message` and
  `messaging.record` all take `via` as a required keyword with no default, so a new caller has
  to say which one it is.
- **A reused proposal keeps its first source.** `dispatch_run` hands back an identical queued
  proposal instead of filing a second one, so if the owner proposed it in the app first, an MCP
  client asking for the same run reads `app`.
- **Audit.**
  - The `worker_message` events carry the view, so the new fields come along: the route's
    `human` event and the watcher's `worker` events both have them.
  - `run_proposal_approved` and `run_proposal_dismissed` add `via` and `mcp_client` to their
    data.
  - The `mcp_call` log line adds `mcp_client` when the request named one.

## Contract (additive, regenerated in the be- PR)
`WorkerMessageView` and `ApprovalProposal` (`ApprovalView.proposal`, the Needs-you card) each get
`via` and `mcp_client`. Both are required but nullable, which is the views' convention (no view
field has a default), and `check_contract_compat.py` calls them additive. The MCP results show
them too: `get_run`'s `chat.latest_message` and each proposal item in `list_needs_you`, with
`mcp_client` wrapped `{"untrusted": …}`.

**Old events still stream.** `floor_stream._chat_frame` validates a `worker_message` event's
data as `WorkerMessageView`. An event written before #346 has no `via`, so it would fail
validation and fall back to a plain `run_event`. The function now adds `via` and `mcp_client`
as null before it validates.

## The client name
- **Where it comes from.** A stateless server gets `initialize`'s `clientInfo` once and never
  again: the request that carries it has no session to tie it to. MCP 2026-07-28 reserves a
  per-request `params._meta["io.modelcontextprotocol/clientInfo"]` for display and logging (see
  `mcp_types._types.CLIENT_INFO_META_KEY`), and `client_name()` in `api/mcp.py` reads that key
  on any request.
- **Today it is mostly null.** The `mcp` 2.3.0 Python SDK fills that key only on 2026-07-28
  sessions (`client/session.py` `_make_modern_stamp`), and PartyFact speaks 2025-11-25 at newest.
  So its calls, and probably Claude Code's, read "via MCP" with no name. Not checked live.
- **`User-Agent` is not used.** It names the HTTP stack (`python-httpx/…`), not the client.
- **Untrusted.** The name is self-reported and unverified, so it never decides anything. Control
  and format characters (Unicode `C*`: line breaks, bidi overrides, zero-width) become spaces,
  whitespace is folded, and the result is clipped to 64 characters (`MCP_CLIENT_CHARS`, the
  CHECK's limit). An empty result is None. The view field descriptions say to render it as text.

## Pitfalls
- **Row offsets in `worker/messaging.py`.** `_VIEW_COLUMNS` now ends with `via, mcp_client`, and
  the queries that select columns after it (`settle_post`, `_MATCH_SQL`, `_PENDING_SQL`) read
  those columns at `_AFTER_VIEW`. Use `_AFTER_VIEW` when you add a view column; never hard-code
  an index.

## The badge (frontend, fe PR for #346)
- **`ViaBadge`** (`frontend/src/floor/ViaBadge.tsx`) renders only for `via === "mcp"`: "via
  MCP", then " · " and the client's name when there is one. `app` and null render nothing, so
  nothing on screen ever reads as "the owner, verified".
- **Where.** The bubble's newest message (`latestMessage(...)`, so the view's
  `chat.latest_message`, the send's reply and the `worker_message` frame all carry it) and the
  run proposal card (`ApprovalView.proposal`). The agent panel's copy of the card gets it too.
- **The name is the client's own words, so invariant 9 applies** (review). It sits behind the
  quotation rule under the "Agent-written text" tag: inside the card's agent block, and in the
  bubble an MCP-sent message takes the worker reply's treatment (rule on the text, which goes
  through `AgentText`; a foot line with the tag and the badge). The name is whitespace-folded,
  clipped to 24 code points with an ellipsis, and rendered through `AgentText` (hidden
  characters shown as code points, as everywhere else) inside a `<bdi>`.
- **Writing escapes from an agent.** The tool layer can turn a typed `\u202e` into the literal
  character before it reaches the file. Write escapes from a script (`chr(92) + "u202e"`) and
  check with `grep -nP '[^\x00-\x7F]'`: the source stays printable ASCII.
- **Live frames.** `readChatFrame` reads a `via` it can't name, or none, as null: a frame never
  loses its message over its route, and never shows a badge it can't back.
- **Fakes.** `api/fake/via.fake.ts` (`VIA_APP`, `viaMcp(name)`). `chatOpen`'s run 44 message is
  MCP-sent ("Claude Code"); `needsApproval`'s proposal is too ("Agent Bricks", through
  `World.proposalVia` by intake id, since the legacy attention item has no route). The app's own
  `POST /api/runs/{id}/messages` records `app`.

## Not done (follow-ups)
- **The text posted to the worker is unchanged.** An MCP-sent message still reaches Claude as
  the owner's own words. Marking it in the posted text needs care: the transcript matcher
  compares that text (#314).
- **Budgets are still shared.** An MCP-only cap on pending proposals can now key on `via`.
