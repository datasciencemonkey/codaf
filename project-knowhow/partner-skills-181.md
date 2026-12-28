# Worker Skills, validate_pwaf and the Evidence Pack (#181, A1)

Spec §10 and §14 step 6, the worker half. The UC skills schema, the main agent's Skills MCP and the
add-skill UI are A2. Code: `backend/codaf/skills/` (mapping, archive), `execution/worker_bootstrap/preparer.py`
(step 7), `backend/codaf/evidence/` (tree, validate, user_agent, templates, pack), `worker/loop.py`
(`_record_evidence_pack`), `api/runs.py` (`results.evidence`, downloads),
`frontend/src/runs/RunResults.tsx`.

## Vendored, pinned, nothing fetched at runtime
- **Partner AI Dev-Kit** `databricks-solutions/partner-ai-dev-kit@16d7c18`: 18 skills in
  `skills/partner/`, plus `validate_pwaf` in `backend/codaf/evidence/pwaf/validator.py`
  (byte-for-byte below a 6-line notice, stdlib only; ruff ignores only upstream's own style codes).
  `UPSTREAM.sha256` in each skills tree, generated from the pinned clone, and the validator body's
  upstream sha256 are checked by tests. See
  `skills/partner/VENDORED.md`.
  - Upstream HEAD has **19** skills. #1 (2026-12-18) added `databricks-partner-access-inventory`,
    which ships a binary `.xlsx` and helper scripts. We left it out for a separate Marketplace
    review.
  - The other 18 are identical at `77b3039` and at the pin.
- **Databricks agent skills** `databricks/databricks-agent-skills` tag `v0.2.73` (`be3d636`): 39
  skills in `skills/databricks/`, taken from `plugins/databricks/claude/skills/`, with no hooks or
  commands. See `skills/databricks/VENDORED.md`.
  - The local plugin cache labelled `0.2.28` matches **no** repo tag, so we pinned a real tag.
  - `databricks-agent-bricks` is gone upstream; its legacy KA/Supervisor guidance moved into
    `databricks-genie-agents`.
- **Licences.** Both repos use the Databricks License. It allows copying and redistribution only
  for use with the Databricks Services, which an App and its Sandboxes meet. We ship the licence
  and NOTICE files and mark changed files.
- **Fetching upstream.** The `gh` token is SAML-blocked for `databricks-solutions` (403), but
  anonymous `git ls-remote` and `clone --depth 1` work because both repos are public. Clone into a
  new temp dir with hooks off and `protocol.allow=never` (recipe in each `VENDORED.md`). In zsh, a
  `$G` holding a git command line does not word-split, so write the flags out.
- **Marketplace audit.** The skills contain `all-apis` and `databricks-cli` (they document the
  public OAuth client). That is fine because `skills/` is outside `backend/codaf`.
  `skills/**` ships in the staged tree, which is checked only for proxy hosts and Night Owl, and
  passes. The skills' `.py` examples are not linted or collected: ruff covers
  `backend scripts tests`, and pytest `testpaths=tests`.

## Tracks and the worker upload
- `Track` (`connected_isv | mcpm | built_on | delta_sharing`, the frontend ids) lives in
  `codaf.skills.partner`. `FactoryConfig.track` (plus `partner_name`, `tps_ticket` for file names)
  is read by the dispatcher into `WorkerAttempt.track`. A non-string or unknown raw track becomes
  None, mirroring the harness fallback.
- Bundles (`TRACK_SKILLS`):
  - Connected ISV and Built-On: all 18.
  - MCPM: 8 skills.
  - Delta Sharing: 9 skills.

  Skills link to each other (`../<skill>/SKILL.md`), so a test keeps every bundle closed under
  links to vendored skills.
- **Every worker** gets the 39 Databricks skills. A track adds its partner bundle, and **a run
  with no track gets all 18** (#334, `devkit-every-sandbox-334.md`). The two sets must not share
  a name (`build_skills_archive` raises).
- Archive: a deterministic `.tar.gz` (members 0:0, mtime 0, gzip `mtime=0`, regular files 0644
  and dirs 0755 only). It refuses symlinks, special files, unsafe names and oversized files.
  Connected ISV: 57 skills, 558 files, 5.1 MB raw, 1.9 MB gz, built in 0.19 s.
- **Step 7 of `prepare_worker`** runs after the bootstrap's privilege drop, the preflight and the
  work-dir check, and before the launch file:
  1. Upload `/tmp/pf-skills-<attempt>.tar.gz` (0600).
  2. Run `SKILLS_SH` **as sandbox-agent**: sha256 check, `rm -rf` each same-named skill dir, then
     `tar -xzf --no-same-owner` into `~/.claude/skills` and `~/.agents/skills`.
  3. `find … -exec sha256sum`, so `check_skills_listing` can demand exactly the archive's files in
     both dirs.

  Any mismatch is `hardening_failed`. The "only install and start run as root" test still holds.
  The real script runs locally in `test_skills_script_unpacks_into_both_dirs_and_lists_hashes`.

### Live (9cefok, `pf-spike-181-6ffd6e`, persistence off, deleted in finally)
- `prepare_worker` with Connected ISV passed in **6.3 s** (create 0.93 s), against 2.3 s in #140,
  which uploaded no skills.
- Both dirs hold 57 entries and 558 files, all owned by `sandbox-agent` 644 with no symlinks. The
  dirs did not exist on the fresh image.
- `claude -p` init event `skills` holds **75** entries: our 57 plus Claude Code's 18 bundled
  skills. There are no duplicates and no namespaced names. Ours also appear in `slash_commands`.
- Preinstalled on the image: no `~/.claude/skills`, no `~/.agents/skills`, no `~/.claude/plugins`,
  and no Databricks plugin. The only `skills` dir is
  `/usr/local/lib/python3.12/dist-packages/skills` (smart-router), and Claude does not load it.
  So nothing clashes and nothing shadows ours.
- Init `plugins` lists two ucode plugins under `/etc/claude-code/ucode-plugins` that contribute no
  skills.
- Not verified live:
  - whether Codex reads `~/.agents/skills` (it needs a model call);
  - whether a project-level `.claude/skills` in the repo shadows a user skill of the same name.
    Repo content is the agent's anyway.

## Evidence pack
- **When:** only after `in_review`, meaning the bundle check passed and the PR opened, and only
  for a factory with a track. It is a **background task** (`FactoryWorker._evidence_tasks`), so a
  slow repo never holds up reconcile of other runs.
  - The child is an **asyncio subprocess**, so it holds no thread of the shared default executor.
    The review measured 12 stalled `to_thread` builds delaying BundleChecker and the SDK calls by
    6 s.
  - `stop` cancels the task. The child's process group is killed, and the pack is recorded as
    `failed` ("interrupted …").
  - A restart does not retry a pack; that is a follow-up. It runs in the app, never in
  the Sandbox. A build that fails or times out is recorded as `status: failed` with a token-free
  reason, and the card says so: a repo cannot hide its evidence by breaking the build. The run's
  outcome never changes.
- **Fail closed:** if any file validate_pwaf would have read was left out (over 1 MiB, past the
  5000-file or 32 MiB caps, an unsafe path such as one over 1024 bytes, an undecodable name, or an
  odd mode; `HeadTree.incomplete`), the pack adds an `evidence-tree-complete`
  FAIL check and the overall result is FAIL. The reviews showed that 4995 padding files, and
  separately a non-UTF-8 file name, hid a hard-coded value and left a PASS. Symlinks, submodules
  and validate_pwaf's own excluded dirs do not count: they are not files it reads from the
  commit. Trees over 50k entries are refused before
  parsing (1M entries used 685 MB RSS). An upstream crash (a directory named `run_tests.sh`
  raises `IsADirectoryError`) becomes a `validate-pwaf-error` FAIL check.
- **Head tree (`source_tree/tree.py`), hostile input:**
  1. Re-check the bundle sha256.
  2. `clone --bare` the origin mirror (`GitHubPublisher.origin_for`, the publisher's cached
     mirror), then `fetch` the bundle branch with BundleChecker's hardened git.
  3. Require `merge-base --is-ancestor base head`.
  4. List the tree with `ls-tree -r -z --long --full-tree`.
  5. Write only `100644`/`100755` blobs, read through `cat-file --batch`, with
     `O_CREAT|O_EXCL|O_NOFOLLOW` 0600 into a fresh 0700 dir.

  Skipped and listed: symlinks, submodules, `.git` paths, `..`, overlong names, files over 1 MiB,
  and validate_pwaf's own excluded dirs. Caps: 5000 files, 32 MiB. There is no checkout, so no
  filters, hooks or LFS run. The tree is deleted once the pack is built.
- **Killable child process (`evidence/runner.py`; its limits are in `source_tree/child.py`):**
  upstream's hard-coded-URL lookahead `(?![>\s]*["']?\s*#)` backtracks quadratically on a whitespace run. Measured: 32 Ki spaces took
  3.3 s and 128 Ki took 45 s, so a 1 MiB file would take most of an hour. A thread cannot be
  stopped, and the reconcile awaits the build.
  - So the whole build (tree, validate_pwaf, proof) runs in a child: JSON spec on stdin, the event
    payload on stdout.
  - The child runs `python -I -c "sys.path.insert(0, <backend>); …runner.main()"` (`child_argv`)
    from a fresh private cwd. `-s -m` was not enough: `-m` puts the cwd on `sys.path`, and the
    review got a planted `json.py` to run there.
  - It gets only `PATH` and `LANG` in its env, its own session, `RLIMIT_AS` 2 GiB (inherited by
    git) and a 120 s wall clock. On expiry the process group is killed and a failed pack is
    recorded.
  - It runs as the app's uid, so this bounds time and memory and keeps repo content from steering
    imports; it is not a privilege boundary.
  - Tests drive the real 200 Ki-space input through a 2 s limit, and plant a `json.py` in the
    child's cwd (the test fails without `-I`).
- **Why not run validate_pwaf on the download:** upstream `rglob` plus `is_file()` follows
  symlinks and reads every file. A FIFO or `/dev/zero` link would hang it, and a link could point
  at app files.
- **`run_validate_pwaf(tree_root: Path) -> dict`** (`codaf.evidence`) is the plain function #182
  can wrap as an agent tool. It returns upstream's
  `{connector_dir, overall, checks[{status,item,detail}], summary{PASS,FAIL,WARN,SKIP}}` with
  `connector_dir` set to `"."`, so no container path leaks.
  - Upstream's hard-coded-credential detail includes repo **file names**, which are untrusted. The
    overview table escapes them: pipes, backticks, angle brackets and Markdown markers.
- **User-Agent proof:** upstream check 1's patterns, copied into `user_agent.py` so the two agree.
  It lists `path:line` and the line text, with control and bidi characters removed, capped at
  200 characters, and at most 20 hits. In the Markdown it sits inside a fence longer than any
  backtick run.
- **Build report:** the shallowest `build_report.md` in the tree (at most 256 KiB), copied as-is.
  If none is found, the pack says "Build report: missing" and leaves the file out.
- **Templates (`evidence/templates.py`):** Connected ISV follows PE's PIRR naming,
  `NN — Partner — Doc type — TPS-XXXX`.
  - PE writes 00–03 and 05 themselves. 04 is the Integration Overview.
  - So the pack is `04 — <Partner> — Integration Overview`, then `04a` PWAF Validation, `04b` Build
    Report and `04c` User-Agent Proof. The letter suffixes follow PE's own 02a/02b and 05b scheme.
  - The partner defaults to the repo owner (cleaned for file names). The TPS suffix is left out
    when `tps_ticket` is unset or not `TPS-<digits>`.
  - The other tracks use `<track>-evidence-overview.md`, `-validate_pwaf.json`,
    `-build_report.md` and `-user-agent-proof.md`. PE has no naming for them yet.
  - **Confirm the 04 mapping with PE.**
- **Storage:**
  - **Authoritative copy:** two `codaf.events` rows (`source='worker'`) written in one fenced
    CTE. `evidence_pack` holds the summary and `files[{name,kind,media_type,size,sha256}]`.
    `evidence_files` holds `{pack_event_id, contents[]}` (base64, same order).
    - The run list's LATERAL reads only `evidence_pack`.
    - The SSE tail (`/api/runs/{id}/stream`) and Path A `follow_run` skip `evidence_files`
      (`type <> 'evidence_files'`).
    - Before the split, every list detoasted the blobs and every tail sent them to the browser and
      the Omnigent client.
  - **Workspace copy:** `SandboxTarget.store_evidence` writes `<run folder>/evidence/<name>` through
    `WorkspaceRunFolderReader.write_file`. It refuses any path but
    `/Workspace/Users/<u>/.partyfact/runs/<id>/evidence/<file>` and uploads `ImportFormat.RAW`. It
    is best effort, and its path is recorded as `stored_in`.
  - **Not verified live:** the RAW upload of `.md`/`.json` with em-dash names (the live agent
    declined a workspace write plus delete outside its brief). If it fails, the pack is still
    served from Lakebase.
  - The workspace copy is written by the background task, after the Sandbox is deleted, and only
    with the live lease (checked right before the write). The run folder is agent-writable from
    any other Sandbox of the same user, so the app never serves from it.
- **One reader (`evidence/store.py`):** `await load_evidence_summary(conn, run_id)` returns the
  re-validated summary, without contents, or None. `await load_evidence_files(conn, run_id)` returns
  `{index: (name, media_type, bytes)}`, all sha256-checked, else `EvidenceUnavailableError`. The
  API uses both. The main agent's `read_evidence` stub (`codaf.agentbricks.tools`, #183) should
  call `load_evidence_summary(conn, run_id=...)`: `build_new_tools` already has `conn`. Wiring it
  is A2's job.
- **API:**
  - `results.evidence` is re-validated: names are `[^/\\\0-\x1f]{1,200}`, kinds come from the
    enum, sha256 must be hex, and the PR link must be on `https://github.com/`. A malformed listing
    serves nothing (whole pack or nothing). A failed pack shows `status: failed` with its reason,
    and no files.
  - `GET /api/runs/{id}/evidence/{index}` (the index into the stored list, so dropped entries never
    shift it) and `/evidence.zip` serve the bytes only if **every** listed file matches its sha256
    (all or nothing). They use `attachment` with an RFC 5987 `filename*` for the em dashes,
    `nosniff` and `no-store`.
- **View:** `parseRunResults(raw, runId)` keeps only links that are this run's same-origin evidence
  downloads. RunsPanel passes `r.run_id`.
  - The validate_pwaf pill is green for PASS, the amber outline for WARN and solid amber for FAIL,
    the same fill-versus-outline split as the judge pills.
  - `styles.test.ts` fails on any `codaf-*` class without a rule, so plain spans carry no class.
  - The Home page's evidence-pack column lost its "Not in this build yet" marker.

## Open items
- **Upstream validate_pwaf's URL check never fires:** any line containing `//`, which includes every
  `https://` line, counts as an example, so `ENDPOINT = "https://acme-prod.azuredatabricks.net"`
  passes "no-hardcoded-credentials". BundleChecker does not scan URLs either. The options are to
  report it upstream (vendored byte-for-byte, so we do not patch it), add an app-side URL and
  warehouse scanner, or accept it. **Owner decision.**
- **Images (Marketplace):** `skills/databricks/*/assets/*.png|svg` (Codex icons) ship byte-for-byte.
  We read "no prebuilt binaries" as executables only. Confirm with the Marketplace PM; the
  options are in `skills/databricks/VENDORED.md`.
- **PE naming:** confirm that the evidence belongs under 04 as 04a–04c.
- **Upstream validate_pwaf (report to the PWAF owners, do not patch):** the hard-coded-value
  check skips any line containing `//`, so a line with a URL never fails it. Its URL lookahead is
  quadratic on whitespace runs.

## Pitfalls
- Running `npx prettier` reflows the whole file: this repo has no Prettier config and lines run to
  100 characters. Don't run it on existing files.
- A test helper that `assert`s on unexpected exec argv (`SimImage`) breaks when the preparer gains
  a step. Add the new `pf-*` tag handler in the same commit.
- `test_worker_publish_145`'s `_Folder` and the CUJ's `_Folder` now have `write_file`. Without it,
  `store_evidence` returns None and the pack is recorded with `stored_in: null`.
