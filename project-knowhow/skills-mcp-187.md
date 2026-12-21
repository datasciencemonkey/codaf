# Skills: UC Skills Schema, Skills MCP and the Add-Skill UI (#187, A2)

Spec §5 (skills through the Unity Gateway Skills MCP) and §10 (where in UC, add a skill any time).
Code: `backend/codaf/skills/` (`uc.py`, `publish.py`, `bundle.py`, `sources.py`, `store.py`,
`service.py`, `mcp.py`), `api/skills.py`, migration 191, `agentbricks/tools.py`
(`build_skills_tools`, `read_evidence`), `evidence/url_scan.py`, `frontend/src/skills/`.
Tests: `tests/test_skill*_187.py`, `test_skills_*_187.py`, `test_url_scan_187.py`,
`tests/skills_support.py` (`FakeUc`), `SkillsView.test.tsx`.

## Research: the real contract (local sources, then live on 9cefok, 2026-12-19)
- **Sources read first:** `databricks ai-gateway --help` (CLI 1.31.0 has `create-skill`,
  `finalize-skill`, `get-skill`, `list-skills`, `update-skill`, `delete-skill`, all *Beta*),
  `databricks-sdk` 0.178 `service/catalog.py` (`AiGatewayAPI.*_skill`, `Skill` dataclass), and the
  `ug` CLI source (`ucode/databricks.py::build_skills_mcp_url`, `ucode/skills_api.py`). The vendored
  `databricks-unity-gateway` skill does not cover skills.
- **Securable:** `SKILL` (`securable_type`), resource name `skills/<cat>.<schema>.<id>`, an
  agentskills.io bundle whose bytes live in the Files API under `/Skills/<cat>/<schema>/<id>/`.
- **Publish = 3 steps:**
  1. `POST /api/2.1/unity-catalog/skills?parent=schemas/<cat>.<schema>&skill_id=<id>` body
     `{"comment": ...}` → 200 Skill (`name`, `etag`, `id`, `effective_owner`, `create_time`, …; no
     `bundle_name`/`description`/`finalize_time` yet). Duplicate → 409 `ALREADY_EXISTS`. Needs
     schema owner or `CREATE_VOLUME` + `USE_SCHEMA`, plus `USE_CATALOG`.
  2. `PUT /api/2.0/fs/files/Skills/<cat>/<schema>/<id>/<path>` → 204. Parent dirs are implicit.
     **An unset `overwrite` replaces**; only `overwrite=false` gives 409
     `FILES_API_FILE_ALREADY_EXISTS`. A path with no skill record → 404.
  3. `POST /api/2.1/unity-catalog/skills/<cat>.<schema>.<id>/finalize` → 200 with `bundle_name`,
     `description`, `finalize_time`. No frontmatter → 400 `SKILL_FRONTMATTER_MISSING`; blank
     description → 400 `SKILL_FRONTMATTER_DESCRIPTION_BLANK`; no SKILL.md → 404. A failed finalize
     changes nothing. A frontmatter `name` ≠ skill id is accepted (`bundle_name` follows the
     frontmatter; the vendored `u2m` folder is `databricks-isv-u2m`).
- **skill_id:** hyphen and underscore fine; uppercase is stored lowercase; `.`, space, `/`, `%`,
  control characters → 400.
- **Read/delete:** `GET`/`PATCH ?update_mask=comment`/`DELETE /api/2.1/unity-catalog/skills/<fqn>`,
  `GET /api/2.1/unity-catalog/skills?parent=…` (`{"skills": [...]}`, unfinalized included),
  `GET /api/2.0/fs/directories/Skills/...` (`contents[{path, is_directory}]`, dirs end in `/`).
- **Default catalog:** `GET /api/2.0/settings/types/default_namespace_ws/names/default` →
  `{"namespace": {"value": "serverless_9cefok_catalog"}}`. Listing catalogs to find it is slow
  (86 mostly empty pages for 45 catalogs).
- **Skills MCP:** `<host>/ai-gateway/skills/?schema=<cat>.<schema>` (trailing slash required; no
  slash → 307). Bearer auth. **Stateless:** no `Mcp-Session-Id`, replies are
  `application/json`, `notifications/initialized` returns 200 `text/plain`. The server answers
  protocol `2025-11-25` whatever you ask. `resources/list`/`prompts/list` → -32601. **Tool errors
  are JSON-RPC `error` objects on HTTP 200** (-32600 "Skill not found: …"), not `isError`.
  Tools: `list_skills{catalog,schema}`, `load_skill{full_name}`, `get_skill_files{full_name,paths}`
  (all-or-nothing), `create_skill`/`update_skill`/`delete_skill` (return CLI text only), and one
  `skill_<cat>.<schema>.<id>` per **finalized** skill (empty input; dotted names that some clients
  reject). Without `schema=` only the six utility tools are listed. Finalized skills are visible in
  about 0.1 s. Uploaded but unfinalized content is served live by `load_skill`; metadata waits for
  finalize.
- **Live spike:** background subagent, throwaway schemas `serverless_9cefok_catalog.pf_spike_skills_3af252`
  and `…_c42c99`, both deleted (`DELETE ?force=true`, then GET 404). No token printed. Not tested:
  non-owner grants, the `ug` proxy auth path, OBO tokens (see below).

## Design
- **Credential:** every Skills-view UC call uses the secure-code provider
  (`SecureCodeSignIn.credential_provider`; `SecureCodeSignIn.workspace_host` was added for this).
  `skills.service.SkillsAccess.signed_in()` is false with no secure-code broker, so writes fail
  closed. Every write route answers 403 `{"error":{"code":"sign_in_required","message":"Sign in
  with secure code to add skills"}}` before any UC call or token request. No new app scope.
- **Schema ownership (review B1):** `UcSkillsClient.ensure_owned_schema` creates the schema or
  accepts an existing one only when `GET /api/2.1/unity-catalog/schemas/<c>.<s>` `owner` equals
  SCIM `/api/2.0/preview/scim/v2/Me` `userName` (`SchemaNotOwnedError`, API 409
  `schema_not_owned`). It runs on catalog save, the bundled publish and every approval: a schema
  someone else pre-created under our name (or a second owner whose email local part maps to the
  same `partyfact_<user_short>`) would otherwise feed the main agent skills nobody approved.
- **Where:** `<catalog>.partyfact_<user_short>`, `user_short` from `jwks_subject` (the DAB binds
  it to `userName`), falling back to `owner_user`. The catalog is picked once
  (`PUT /api/skills/settings`, prefilled from the default-namespace setting) and kept in
  `codaf.skills_settings` (migration 191, build-plan issue 9's block).
- **Vendored publish:** `publish_vendored` creates the schema (409 = exists), then per skill
  create → upload all → delete stale files → finalize → set the comment to
  `PartyFact skill, bundle sha256 <hash>`. The stamp is written last, so a crashed publish is
  redone and an unchanged skill is skipped (second run: zero PUTs). 57 skills run as a background
  task; the page polls progress.
- **Add skill:** validate → `codaf.skill_additions` row `pending` (contents as base64 JSONB;
  lists never select it) → the owner approves with `expected_sha256` → `claim_for_publish`
  (`pending → publishing` only for that sha, then re-validates the stored bytes and recomputes the
  hash) → `publish_bundle` → `published`. A bundled skill's id or SKILL.md name is refused (at add
  and again at approve). **Any** publish failure (an expired token between the sign-in check and
  the call, a transport error, a schema we no longer own) marks the row `failed` (review S2); a
  row stuck in `publishing` for 10 minutes (a restart mid-publish) can be rejected.
  `POST /additions/{id}/remove` deletes a published skill in UC and sets `removed`, which also
  keeps it out of later worker archives (review S4). Publishing a name marks older published rows
  of it `superseded`, and Remove clears every published row of the name, so an older version never
  comes back to workers (re-review). `finish_addition` only moves rows that are still `publishing`.
- **Validation (`bundle.py`), all in memory:** parts `[A-Za-z0-9_][A-Za-z0-9._-]*` (no `..`,
  backslash, absolute), depth ≤ 8; dotfiles, `.git`/`.github` trees and `__MACOSX` are **skipped**
  (never published) rather than fatal. Added skills (`ADDED_LIMITS`): 200 files, 512 KiB/file (the
  worker archive's cap), 1 MiB total, SKILL.md ≤ 64 KiB, so the preview shows every text file in
  full and the owner reads every byte they approve. Regular files only, no exec bit, no
  symlink/hard link, no duplicate zip member; UTF-8 text without NUL or hidden characters
  (`Cc`/`Cf`/`Co`/`Cn` and bidi, so zero-width and Unicode-tag "ASCII smuggling" text is refused;
  widened by #233 to everything the review chips, ZWJ and any BOM included: `skills-asks-233.md`)
  or magic-checked png/jpeg/gif (text-checked too when it decodes as UTF-8). Frontmatter through a `SafeLoader` subclass that
  refuses anchors and aliases (deep nesting's `RecursionError` is a validation error);
  agentskills.io name; description ≤ 1024 chars; no `hooks`/`allowed-tools`/`model` keys.
  Vendored skills use `VENDORED_LIMITS` (the archive caps, no text review) and all pass.
- **Upload cap pitfall (review S1):** the app's middleware caps every mutating body at 1 MiB
  (`config.max_body_bytes`); base64 inflates by 4/3, so uploads are capped at 700 KiB. A larger
  body is a plain 413 `{"detail": ...}` (the view shows `detail` too).
- **Git URL (`sources.py`):** only `https://github.com/<owner>/<repo>[.git]` or
  `.../tree/<ref>/<folder>` (ref = one segment). No userinfo, port, query or fragment. Fetched
  anonymously in process from `https://codeload.github.com/<o>/<r>/tar.gz/<ref>` (`HEAD` works),
  `follow_redirects=False`, `trust_env=False`, 32 MiB cap, streamed into a fresh `mkdtemp` (0700)
  that is always removed, then read with `tarfile` `r|` behind a 128 MiB decompression fuse.
- **UC name:** `<cat>.<schema>.<skill>` read through the Files API with the secure-code token.
- **Main agent:** `list_skills`, `load_skill`, `read_skill_files` FunctionTools (in
  `MAIN_AGENT_TOOLS`). Since #264 a built-in name is served from the app bundle and the rest
  from the owner's schema (`builtin-skills-on-264.md`); names are bare skill ids (no dots, so no other
  schema), paths go through `check_path`. `SkillsMcpClient` refuses any remote tool outside
  `READ_TOOLS` and never lists `skill_*` tools. Token: the turn's (OBO, else broker), in memory.
  **OBO reaching `/ai-gateway/skills/` is not verified live** (the app has the `ai-gateway` scope).
- **Workers:** `prepare_worker` reads published additions at each attempt (`added_skills` loader
  wired in `worker_bootstrap.build_prepare_worker`) and adds them to the archive; a vendored name
  wins, and an unsafe or over-cap addition is left out rather than failing the run.
- **`read_evidence`:** `await load_evidence_summary(conn, run_id)`; `not_found` when none.

## URL / warehouse scanner (`evidence/url_scan.py`)
- A separate `codaf-url-scan` check appended to the pack's checks (a hit makes overall FAIL, like
  `evidence-tree-complete`), plus `url_scan {found, hits_total}` in the summary and the run card
  ("N hard-coded URL or warehouse lines"). The vendored validator is untouched.
- Flags AWS/GovCloud/Azure/Azure Gov/China/GCP workspace hosts, `/sql/1.0/warehouses|endpoints/<16
  hex>`, `warehouse_id: "<16 hex>"`, and cluster HTTP paths, on any line (including `//` and `#`).
  Skips prose files (`.md .txt .rst .template .example`), `EXCLUDED_DIRS`, binaries, `accounts.`/
  `login.` hosts, placeholder words, and a match right after `e.g.`/`example:`.
- Linear patterns: 3 × 200 000-space lines scan in well under 2 s (upstream's lookahead would take
  minutes).

## Capture (no new Chrome test)
- Throwaway `/tmp/cap187/capture_187.py` (the #184 recipe: `CAP_OUT=... PYTHONPATH=tests:/tmp/cap187
  uv run --no-sync pytest -p conftest -o addopts="" -s <file>`) runs `DualListenerServer` with
  `app.state.skills_access = SkillsAccess(provider, host, FakeUc().transport())`, publishes the 57
  vendored skills into the fake, and seeds a hostile pending addition (`<img onerror>`, Markdown
  link, "ignore previous instructions") plus a published one. Signed in/out × 1440x900/390x844 ×
  light/dark, plus approval-card viewport shots. Probes: 0 images, 0 links in the untrusted card,
  Approve disabled when signed out, no overflow, no layout violations, no console errors.
- **Pitfall found there:** the global `input { flex: 1 1 200px }` becomes a 200 px *height* in a
  column flex label. Set `flex: 0 0 auto` on inputs inside column fields.

## CI pitfall: a bytes parameter is the test id
- `@pytest.mark.parametrize` turns a `bytes` value into the node id. `b"x" * (32 MiB + 1)` made
  a 33,554,547-character id; CI's `uv run pytest -v` prints every id to the step log pipe, and
  the backend job hung for over an hour (locally, and in CI with output to a file or with `-q`,
  the suite passes in about 50 s). Give hostile-input parametrizations explicit `ids=`. Check
  with `pytest --collect-only -q | awk '{print length($0)}' | sort -n | tail -1`.

## Follow-ups not done here
- Approval rows carry no row HMAC (the MCP write queue does): a DB writer could swap a pending
  bundle and its sha together. The claim re-validates and re-hashes, but against the same row.
- A skill published from another PartyFact install, or deleted in UC directly, is not reconciled.
  Changing the catalog leaves earlier added skills published in the old schema (workers keep them).
- Non-github.com git hosts are refused (in-process fetch relies on codeload tarballs).
- The Skills MCP with an OBO token, and non-owner grants, are unverified live.
