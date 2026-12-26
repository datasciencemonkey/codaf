# Implementation guide

This guide shows how to build the validation edition on top of the code at `d7c132c`. Code marked **Tested** ran in a scratch copy of the repo; the full files are in [tested-code.md](tested-code.md). Code marked **Pseudocode** has not run. The real repo has not been changed.

## How the pieces fit

A partner starts a validation once. It then moves toward one outcome, every blocker verified, over as many days and sittings as it takes. Three layers make that durable, and each has one job.

```
Validator ---start, upload, comment---> VALIDATION RECORD <---> Outer loop (30 s, plain SQL)
    |                                   (codaf schema)                 | ready rows
    v                                   what is proven                 v
Main agent (Agent Bricks) <--reads----> what is open     <------ DBOS workflow (dbos schema)
 one live chat turn     proposes        what is waiting                | one step per rule
 (agentbricks schema)                   and for what                   v
                                             |           <------ Reviewer (OpenAI Agents SDK)
                                             v                   writes checked evidence
                              Ready to submit: every blocker verified
```

Validator · Presses Start, uploads, comments · Each one wakes parked work\
Main agent on Agent Bricks · One live chat turn at a time · Reads status, proposes next step\
Outcome: ready to submit · When every blocker is verified · Validator approves the report\
Validation record · What is proven · What is still open · What is waiting, · and what for · Can wait for weeks\
Outer loop, every 30 seconds · Plain SQL, no model call · Finds what is ready to run\
DBOS workflow · Resumes after a crash · Parks or finishes, then ends\
Inner loop: reviewer agent · OpenAI Agents SDK, one rule a step · Writes checked evidence\
One Lakebase database, three schemas: agentbricks, codaf and dbos

| Layer | Owns | Survives a restart because |
| --- | --- | --- |
| Agent Bricks (`DurableAgentServer`) | One chat turn, its live stream, the transcript | Its own tables in the `agentbricks` schema |
| Validation record | What is proven, what is open, what is waiting | Rows in the `codaf` schema |
| DBOS | Finishing a piece of work that has started | Step checkpoints in the `dbos` schema |

All three use the same Lakebase database and the app's own service principal.

**Waiting is a row, not a running workflow.** A check that needs an upload, a date or the validator is parked in Lakebase, and its workflow ends. DBOS resumes a workflow only on the same application version, and moving running work to a new version automatically is part of its [paid extensions](https://docs.dbos.dev/python/tutorials/upgrading-workflows). A parked row has no version, so it can wait for weeks across releases.

**Outer loop, inner loop.** The outer loop is plain SQL every 30 seconds with no model call. It decides what is worth running. The inner loop is the reviewer agent, and it runs only for work that is ready.

## Durable sleep, schedules and events

This is the main job of the design. A check can stop for minutes or weeks, and everything needed to continue is a row in Lakebase. While it waits, no workflow is running and no process has to stay up.

| Need | In code | Row in Lakebase | What wakes it |
| --- | --- | --- | --- |
| Durable sleep | `raise WaitFor("time", until=t)` | `waiting_for = 'time'`, `due_at = t` | The date passes |
| Wait for an event | `raise WaitFor("upload")` | `waiting_for = 'upload'` | A matching row in `validation_events` |
| Event or deadline, whichever is first | `raise WaitFor("upload", until=t)` | Both of the above | Either one; `input["timed_out"]` says which |
| Repeat on a schedule | Create the row with `repeat_every = '1 day'` | Each finished run books the next one | The date passes |
| Wait for a person | `raise NeedsValidatorError` | `waiting_for = 'validator'` | They open the app |

Event topics today are `upload`, `comment` and `commit`. A new kind of event is one more topic and one `add_event` call.

- **Events are saved first, then matched.** An upload that lands while a check is still running is not lost, because the check finds it as soon as it parks.
- **After waking, a check runs its `do` function again from the top** with the event's payload added to `input`. Save any progress worth keeping before raising `WaitFor`.
- **Timing is approximate.** The outer loop looks every 30 seconds, and only while the app is running. If the app was stopped, a due check runs when it starts again.
- **Schedules do not pile up.** The next run is booked only when the last one finishes. After downtime there is one catch-up run, not one for each missed period.
- **Repeating checks end** when the report is submitted. The yearly renewal is separate and starts then; see the next section.

**Why not DBOS's own sleep, messages and schedules?** They are durable too, and they suit short waits. But a workflow in the middle of a DBOS sleep belongs to one application version, so a release can strand it. A row has no version. It is also easy to show on screen, change or cancel.

## Yearly renewal

**This is why waiting has to be durable.** A validation is good for a period, one year by default. The validator sets the schedule in the app. When it comes due, the app reviews the product again and says what is no longer compliant.

**Tested** with a year shortened to seconds: `validation/renewal.py` and `changes` in `validation/status.py`.

1. The validator approves the report. `submitted()` sets `valid_until` and `next_check_at`, which is 30 days earlier.
2. When `next_check_at` passes, `open_due()` opens the next cycle with the **latest commit** and the **rule pack shipped with the app today**. The submitted cycle never changes.
3. The review runs. Checks that need a person, such as a new recording, are parked as usual.
4. `raise_alerts()` compares the new cycle with the last submitted one. Each alert is raised once.
5. The validator fixes what broke, approves the new report, and the clock starts again.

| Alert | Meaning |
| --- | --- |
| `renewal_started` | The renewal is open and needs the validator |
| `no_longer_compliant` | New evidence shows a rule is broken. Raised as soon as it is found |
| `needs_new_evidence` | A rule that passed, or a new rule, has no proof yet. Raised when nothing is left to run |
| `lapsed` | The validity date passed without a new report |

**Missing evidence is never reported as non-compliance.** An overdue recording does not mean the product broke.

A renewal is a new cycle. `repeat_every` on a work row is different: it repeats one check inside an open cycle, such as a weekly log query, and it ends when the report is submitted.

### Reaching the validator

**Not built.** An alert on the Floor is not enough, because nobody may open the app for a year. Two platform facts shape the answer:

- A running app is billed the whole time, and a stopped app cannot wake itself ([Databricks community answer](https://community.databricks.com/t5/data-engineering/databricks-apps/td-p/158552)).
- Databricks notifications can be set up only for Databricks SQL and jobs ([docs](https://docs.databricks.com/aws/en/admin/workspace-settings/notification-destinations)).

So use a small Databricks job in the partner's workspace, weekly by default:

```
start the app if it is stopped
wait for one pass of the outer loop
unseen = GET /api/validation/alerts?unseen=true
if unseen: finish in the state that sends the job's email to the validator
if the job started the app and nothing is running: stop it
```

As a backstop, Databricks holds the submitted report and its dates, so the partner engineer's copy of the app can list validations that are about to lapse.

**To settle before building it**

- Whether a Marketplace install can create this job, or the validator has to add it from the setup page.
- Whether the renewal review can run without the validator. Today it needs their sign-in, so it parks until they open the app. If the app's own identity may call the model, public repos can be reviewed unattended (Q2).
- Who receives the email after a handover to a new validator.
- What a lapsed validation means for the partner. That is a program decision, not a code one.

## Refreshing skills and rules from GitHub

**Direction from the owner; details proposed, not built.** Partners are checked against public skills, and the app picks up updates from Databricks’ GitHub repo without a new app release. The source is [partner-ai-dev-kit](https://github.com/databricks-solutions/partner-ai-dev-kit), which PartyFact already bundles in `skills/partner/`. The bundled commit, `16d7c18`, was still the newest on 2026-12-26.

| When | What happens |
| --- | --- |
| Partner signs in | Check for a new version, at most once a day |
| Update found | Download it, check it and store it for next time |
| Validation in progress | Keep the version its cycle started with |
| New cycle or yearly renewal | Use the latest stored version |
| GitHub can’t be reached | Use the last good copy, or the bundled one |

- **Pin the version per cycle.** `rule_pack` and `rule_pack_sha256` on `validation_cycles` already hold it. Record the skills commit as well, and put both in the report, so Databricks checks against the same version.
- **Refresh text and rules only, never code.** The base spec rules out installing packages at runtime. `validate_pwaf` is Python, so it changes only with an app release.
- **Skills are guidance, not pass or fail rules.** The rule pack needs its own versioned file, ideally published in the same repo.
- **Reuse what exists.** `backend/codaf/skills/sources.py` fetches a skill from a GitHub link without running anything, and `bundle.py` validates it.
- **An update can trigger an early recheck.** Tell a validated partner that the rules changed. Do not change their submitted result.

**Dependency:** the dev kit has no release tags, and its version still says 1.0.0 although a skill was added on 2026-12-18. Follow tagged releases, not the main branch. Until tags exist, keep the bundled copy.

If the owner confirms these details, they replace [design-spec.md](design-spec.md)’s decision to ship the rules only inside the app. `current_pack` in `renewal.py` is the one place that chooses the version.

## Why the chat is not wrapped in DBOS

DBOS works with the OpenAI Agents SDK much as it does with Pydantic AI: model calls become steps, and you mark your own tools as steps. Three differences matter in this repo.

| Fact | Consequence |
| --- | --- |
| `DBOSRunner` (`dbos-openai-agents` 0.3.0) has `run` and `run_sync`. Its streaming method raises `NotImplementedError` | The chat uses `Runner.run_streamed`, so it cannot move to `DBOSRunner` without losing live text |
| `_recover_invocation` ends an interrupted turn on purpose, because the user's token is gone | A second engine replaying the same turn would undo that decision |
| `DBOSRunner` stores each model response, and a tool marked as a step stores its result | A reviewer run through it would save the partner's source code in the database |

So the chat stays on Agent Bricks. The reviewer uses the SDK's ordinary `Runner.run`, inside one DBOS step per rule. The step returns only a word such as `supports`.

## What was tested

One process ran the repo's real `AgentBricksMainAgent`, the real migrations and DBOS 3.9.0 together on a local Postgres. Models were fakes. The database password changed on every new connection and the old one stopped working at once, which is harsher than Lakebase.

| Test | Result |
| --- | --- |
| Five racing starts, plus a chat turn during the review | One workflow ran; the chat answered normally |
| Sleep that spanned an app shutdown and a new workflow version | Stayed asleep until its time, then ran under the new version; no workflow was live while it slept |
| Upload saved while the app was stopped | The check ran with the file path when the app started |
| Upload sent twice while the check was still running | Not lost; the check ran once with it |
| Upload with a deadline, and no upload | Woke at the deadline with `timed_out` true |
| Repeating check, with the app off for several periods | One catch-up run; it stopped after the validation was submitted |
| Renewal came due while the app was off | The next cycle opened at the next start; the review waited for the validator |
| A rule broke since last year | One `no_longer_compliant` alert, with no repeats after a restart |
| The rule pack gained a rule | The new cycle used it and raised `needs_new_evidence` |
| App killed in rule 3 of 4 | Rules 1 and 2 were not repeated; rule 3 started again |
| Validator not signed in | The work parked with no model call; it ran on their next visit, even after a restart |
| Killed, then restarted while the validator was away | Kept the finished rule, parked, and finished the rest on their return |
| Workflow ended but the row still said running | The outer loop gave it a new attempt |
| Workflow version changed mid-run | The outer loop moved it to a new attempt; finished rules were kept |
| Second app instance started during a review | One rule was reviewed twice; no duplicate rows |
| Source text and user token searched for in all three schemas | Source text only in the record, as cited lines; the token nowhere |
| Password failures in the Postgres log | None |

**Not tested:** Lakebase itself, a real app redeploy, a live model, and a fetch from GitHub (the test used a Git bundle).

## Step 1: the developer mode flag (V1)

**Tested.** With the flag on, the repo's test suite gave the same result as the untouched repo: 1,762 passed, and the same 6 failed in both because of the test machine.

```python
# config.py, in load_settings()
developer_mode = _parse_bool(source.get("CODAF_DEVELOPER_MODE"), default=False)
if developer_mode and build_variant == "marketplace" and not dev_mode:
    raise ConfigurationError("CODAF_DEVELOPER_MODE=true is forbidden in Marketplace builds ...")
...
if not developer_mode:            # one switch: no advanced feature survives it
    enable_terminal = enable_run_terminal = enable_omnigent_host = False

# server.py
enable_omni = settings.enable_omnigent_host        # was read from os.environ, which skips the flag
worker_coro = rt.run_worker_loop if rt.settings.developer_mode else None
```

Add `MOUNTED_WHEN = "developer_mode"` to these 12 modules in `api/`: `attention`, `factories`, `floor_stream`, `github`, `mcp`, `omnigent`, `run_archive`, `run_chat`, `run_terminal_control`, `runs`, `sandboxes`, `terminal`. `run_terminal` keeps its own flag, which now also needs developer mode.

**Still to do in this step**

- `api/auth.py` mixes sign-in status with the secure-code routes, and `api/floorplan.py` mixes the agent and conversation with runs and approvals. Split each file so the developer half can carry the flag.
- `bootstrap_runtime` still builds the worker, publisher, Sandbox client and GitHub vault. Build them only in developer mode.
- `/api/health/ready` already treats a missing worker as healthy, but `/api/agent` and `/api/setup/status` need checking.
- About 200 existing tests cover developer features. Turn the flag on in their shared fixtures instead of changing the default.
- The build variants today are `marketplace` and `dev`. `app.yaml` sets `marketplace`, so a Labs developer changes both lines.
- The audit script checks for an exact scope list. Give it one list per edition.

## Step 2: tables, statuses and rules (V2)

**Tested:** the migration, the status function and the citation check. The SQL is in [design-spec.md](design-spec.md).

- Use migration **211**. The repo gives each build-plan issue its own block of numbers: 191 to 199 belong to issue 9, and 201 to 209 to issue 10.
- `validation_work` holds one row per thing to do. Its state is the whole pause and resume mechanism.

```
proposed --Start--> ready --> running --> done
                      ^          |
                      |          +--> waiting (time | event | validator)
                      +---- wake --------+
```

Every change of state is one guarded `UPDATE ... WHERE state = ... AND attempt = ...`, so repeats and races do nothing. Parking adds one to `attempt`, which gives the next run a new workflow id.

## Step 3: DBOS on the app's Lakebase (V9, build this before V5)

**Tested.** DBOS documents a [Lakebase connection](https://docs.dbos.dev/integrations/lakebase) that passes in your own SQLAlchemy engine. The same idea fits here, but the app already has a credential refresher, `LakebaseOAuthCredentialProvider`, so reuse it and do not create a second one.

```python
class DurableRuntime:                                   # validation/durable.py
    def on_app_loop(self, coro, *, timeout):            # called only from DBOS threads
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout)

    def _connect(self):                                 # called for every new connection
        info = self.on_app_loop(self._resolve_conninfo(), timeout=30)   # fresh credential
        return psycopg.connect(info, ...)

    async def start(self):
        self._loop = asyncio.get_running_loop()
        self._engine = sa.create_engine("postgresql+psycopg://", creator=self._connect,
                                        pool_size=4, max_overflow=0, pool_pre_ping=True,
                                        pool_recycle=14 * 60)
        await asyncio.to_thread(self._launch, {
            "name": "partyfact",
            "system_database_engine": self._engine,
            "dbos_system_schema": "dbos",
            "application_version": "validation-1",      # not the app release
            "executor_id": "app",
            "use_listen_notify": False,
        })
```

| Setting or rule | Why |
| --- | --- |
| Pass the same conninfo source that `build_engine` in `agentbricks/store.py` gets (`pool.conninfo`) | One credential refresher for all three schemas |
| Never call DBOS on the app's event loop; use `asyncio.to_thread` | A new connection needs that loop to get its password, so a blocked loop would wait on itself |
| Write workflows and steps as plain `def`, and reach async code with `on_app_loop` | The pool, model client and token cache belong to the app's loop; DBOS runs work on its own threads |
| Fixed `executor_id` | A restarted app picks up what the last process left |
| `application_version` changes only when the steps change | If it followed the app release, every release would interrupt running work |
| `use_listen_notify: False` | Nothing uses DBOS messages, so this saves a held connection. DBOS says it cannot be changed after the first launch |
| Pool of 4 | The app already uses up to 12 connections, and Agent Bricks up to 5 |

**Check on real Lakebase:** the service principal can create the `dbos` schema (it already creates `agentbricks`), and whether the 2-second queue poll keeps the database from scaling to zero while the app is running.

**Boot order** in `bootstrap_runtime`: open the pool, run migrations, build the main agent, set `workflows.services`, then `await durable.start()`, then start `sweep_loop`. DBOS starts recovering work as soon as it launches, so the services must be set first. **Shut down in reverse**, and stop DBOS before closing the pool.

## Step 4: the durable work (V9)

**Tested.** There is one workflow for every kind of work.

```python
@DBOS.workflow(name="validation_work_v1")               # validation/workflows.py
def run_work(work_id, attempt):
    item = _begin(work_id, attempt)                     # ready -> running
    if item is None:
        return "stale"                                  # cancelled, or a newer attempt owns it
    try:
        for unit in _plan(item):                        # rules not answered yet
            _unit(item, unit)                           # one rule = one step
    except WaitFor as wait:                             # durable sleep starts here
        _park(work_id, attempt, wait.what, wait.until)  # running -> waiting
        return "waiting"
    except Exception as exc:
        _finish(work_id, attempt, "failed", type(exc).__name__)
        return "failed"
    _finish(work_id, attempt, "done", None)
    return "done"

async def sweep_loop(...):                              # the outer loop, every 30 s
    open_due_renewals(); raise_alerts()                 # yearly renewal
    wake_on_events()                                    # saved events not seen yet
    wake_due()                                          # dates that have passed
    if validator_here(): wake_validator()               # their token is in memory
    repair_lost()                                       # workflow ended, row did not
    dispatch_ready()                                    # ready rows -> DBOS queue
```

- The workflow id is `work:<work_id>:<attempt>`. Queueing it twice is harmless.
- `_plan` skips rules that already have an observation. That is why a new attempt never pays for finished work.
- DBOS never reruns a finished id. Without `repair_lost`, a row whose workflow died would stay stuck; this happened in testing.
- **Never pass a token, file text or model answer as a step argument or result.** DBOS stores both.

**What wakes parked work**

| Event | Code |
| --- | --- |
| Recording or bundle uploaded | `await record.add_event(event_key=<sha256>, cycle_id=..., topic="upload", payload={"path": ...})` |
| Partner comment confirmed in chat | Store it as an `owner` observation, then `add_event(topic="comment", work_id=...)` for the check it affects |
| Validator opens the app | Nothing to call: `sweep_loop` sees the token in `OboTokenCache` |
| A date passes (logs due, reminder) | Nothing to call: `wake_due` |
| New commit | Start a new cycle with new rows; cancel the old cycle's open rows |

## Step 5: the repo reviewer (V5, V6, V7)

**Tested** with a fake model. Q1 must be answered before this is merged.

```python
async def do(self, item, rule_id):                      # validation/review.py, one rule
    token = self._token()                               # read now, kept in memory only
    if token is None:
        raise NeedsValidatorError
    tree = await self._tree(item)                       # one commit, no checkout
    reviewer = Agent(name="PartyFact reviewer", instructions=INSTRUCTIONS,
                     model=self._model(token),
                     tools=[list_repo_files, read_repo_file, search_repo, submit_finding],
                     tool_use_behavior={"stop_at_tool_names": ["submit_finding"]})
    await Runner.run(reviewer, question, max_turns=25,  # plain Runner: see above
                     run_config=RunConfig(tracing_disabled=True))
    observation, evidence = check_finding(tree.root, answer, incomplete=tree.incomplete)
    await record.observe(..., observation, evidence)    # evidence goes to the record only
    return observation                                  # all that DBOS stores
```

- `_tree` uses a new `materialize_commit`, split out of `evidence/tree.py`. The 39 existing evidence tests still pass. It takes a public GitHub URL or a Git bundle.
- The model answers one rule. The app fills in the rule id and commit, so the model cannot choose them.
- If any file was too large to read, `supports` is stored as `not_found`, and a person looks.
- `model` wraps the same client as `_model_for` in `agent.py`. Move that method into a shared helper.

**Still to do:** run `materialize_commit` in a killable child process as `evidence/runner.py` does; call `forget()` when work ends, so the temporary copy is deleted; and turn unexpected errors into short codes inside `do`, because DBOS also stores the text of an error a step raises.

## Step 6: connect the main agent (V4)

**Pseudocode.** The agent reads the record and proposes. Only a button press starts work.

```python
# interfaces/main_agent.py: extend the allowlist
MAIN_AGENT_TOOLS |= {"get_validation", "propose_validation", "propose_review"}

# agentbricks/agent.py: tool_names and _tools_for must agree, or every turn raises
VALIDATION_TOOLS = {"render_surface", "list_skills", "load_skill", "read_skill_files",
                    "get_validation", "propose_validation", "propose_review"}
tool_names  = VALIDATION_TOOLS | (DEVELOPER_TOOLS if developer_mode else {})
_tools_for  = [t for t in all_tools if t.name in self.tool_names]

# _turn_context: add the status block beside the summary, in the same untrusted channel
status = render_status(outcome(rules, await record.by_rule(cycle_id)), open_work)
context = "\n\n".join(b for b in (status, summary_ctx) if b)   # -> summary_input_filter

# the tool only writes a proposal
async def propose_review(repo, ref):
    slug   = repo_slug(repo)                        # existing check
    commit = await resolve_commit(slug, ref)        # full 40-character sha
    row    = await record.propose(kind="repo_review", input={"commit": commit, ...})
    return {"status": "proposed", "work_id": row.id}    # card: "Your repo will not be changed"

# api/validation.py: the Start button (owner, Origin and CSRF checks as on every POST)
@router.post("/api/validation/work/{work_id}/start")
async def start(work_id):
    await record.start(work_id)                     # proposed -> ready, one guarded UPDATE
    await dispatch_ready()                          # or the sweep does it within 30 s
```

Results reach the chat through the record. When work finishes, the next turn's status block has it, and the Floor shows it at once. DBOS never starts a chat turn.

## Step 7: keep moving toward the outcome

**Pseudocode**, except `outcome` and `missing_sources`, which are written in `validation/status.py`. Call this when work finishes and when a cycle starts.

```python
async def refresh_open_work(cycle):
    rules, seen = load_pack(cycle.rule_pack), await record.by_rule(cycle.id)
    if outcome(rules, seen)["ready_to_submit"]:
        return                                      # the Floor offers the report
    need = missing_sources(rules, seen)             # source -> rule ids
    if "recording" in need:                         # one row per gap; repeats do nothing
        await record.ensure_open("recording", waiting_for="upload", rules=need["recording"])
    if "log_query" in need and cycle.has_run_once:
        await record.ensure_open("log_query", waiting_for="time", due_at=now() + 1 hour)
    # still incomplete after a week? a repeating row can re-check or remind
```

- `ensure_open` needs a unique key on cycle, kind and rules, so calling it twice adds nothing.
- The agent words the request ("Record sign-in as a non-admin"). Code decides what is missing.
- A failed blocker is not retried. It waits for a new commit, which starts a new cycle.
- For a reminder, use `WaitFor("upload", until=t)` and mark the item overdue on the Floor when `timed_out` is true.

## Step 8: the remaining parts

**Pseudocode.** Each new kind of evidence is one more `plan` and `do` pair, registered in `services.handlers`.

```python
# V10 log queries: validation/log_queries.py
plan(item) = [r for r in rules if "log_query" in r.requires and not answered(r)]
do(item, rule):
    token = token_or_raise()                        # else parks for the validator
    rows  = await run_sql(token, PACK_SQL[rule], params={window, partner_pattern}, limit=1000)
    if not rows and within_delay(item): raise WaitFor("time", until=now() + 1 hour)
    await record.observe(source="log_query", evidence={"row_count": n, "query_id": id})

# V11 recordings: validation/recordings.py
upload:  stream the file to a UC volume with the validator's token; size cap, checksum, expiry
         await record.add_event(digest, cycle_id, "upload", payload={"path": path})
plan:    ["events"] + rules that need a recording
do:      "events" -> Gemini lists what happens, with timestamps and no judgment
         rule     -> match events to the rule; cite timestamps, never "verified by video"

# V3 named validator: auth/install_owner.py
assign(email)  : allowed only for the installer; stores a pending name, gives no access
accept()       : verified sign-in must equal the pending name; then replaces the owner row
handover(email): same two steps; keep a history row; clear OboTokenCache; start a new chat

# V8 export: validation/export.py
report = {rule_pack, sha256, commit, app_release, validators, statuses, evidence_types,
          citation_hashes: [hmac(salt, path + line + text)]}
validator sees these exact bytes -> approves -> file is written -> cycle.submitted_at

# V12 Databricks side: validation/compare.py
import report -> validation_imports (never observations)
hide the partner's statuses until every video rule has a Databricks observation
result(rule) = confirmed | partner_attested | disagree | not_covered
```

The claim flow has "deliberately no unclaim or transfer" today, so V3 changes a stated security rule. Get it reviewed on its own.

## Build order

1. **V1** the flag, then the two file splits.
2. **V2** the tables, statuses and draft rule pack.
3. **V9** DBOS and the outer loop. First run the crash tests above on a real Lakebase.
4. **V5 and V6** the reviewer, once Q1 is answered.
5. **V4** the agent tools and Start card. This completes a usable first version for public repos.
6. Then V7, V8 with the yearly renewal, V10, V11, V3, V12 and V13. V3 must land before any real partner uses it.
