# Vendored: Partner AI Dev-Kit skills and `validate_pwaf`

These files come from the public repo
[`databricks-solutions/partner-ai-dev-kit`](https://github.com/databricks-solutions/partner-ai-dev-kit),
copied flat and pinned (PartyFact spec §10, issue #181). Upstream's `install.sh` is not used:
it nests skills one level too deep and aborts on `cp -r rules`.

| | |
|---|---|
| Commit | `16d7c18a823c75c60b5df07fcdf07847259e20e3` (2026-12-18, "Merge pull request #1 …") |
| Upstream version | `1.0.0` (`VERSION`) |
| Licence | Databricks License (`LICENSE.md`, "DB license"), plus `NOTICE.txt`. Both are copied unchanged here and next to the vendored Python. |

## Licence conditions we follow
The Databricks License allows copying, modifying and redistributing the files **only for use with
the Databricks Services**. PartyFact is a Databricks App and the skills run in Databricks Sandboxes,
so that condition is met. We also have to:
- ship a copy of the licence: `LICENSE.md` here and in `backend/codaf/evidence/pwaf/`;
- keep the attribution notices: `NOTICE.txt` in both places;
- mark modified files: only `backend/codaf/evidence/pwaf/validator.py` is modified, and only by a
  six-line header comment. Every skill file is byte-for-byte upstream (`UPSTREAM.sha256`).

This repo's MIT licence does not cover these files.

## What is vendored
- `skills/partner/<skill>/`: the 18 Agent Skills in upstream's `manifest.json` before #1, each the
  whole upstream `skills/<skill>/` folder: `adding-databricks-connector`, `build-report`,
  `connector-structure`, `connector-testing`, `databricks-connect`, `go-sdk`, `go-sql-driver`,
  `java-jdbc`, `java-sdk`, `nodejs-sql-driver`, `python-dbconnect`, `python-sdk`,
  `python-sql-connector`, `python-sqlalchemy`, `rest-api`, `telemetry-attribution`, `testing`,
  `u2m`. These 18 folders are identical at `77b3039` (the last commit before #1) and at the pin.
- `backend/codaf/evidence/pwaf/validator.py`: upstream `mcp/tools/validator.py` (`validate_pwaf`),
  whose body below the six-line notice has sha256
  `5162c28f384943613b10cd2b5a673662c17f729d9f987298ab9539f8d2259f73` (checked by a test). It needs
  only the standard library, so `uv.lock` is unchanged. It runs in the app, called as plain Python
  (`codaf.evidence.run_validate_pwaf`), and never in a Sandbox. Ruff ignores only upstream's own
  style findings for it (`I001 F401 E501 S110 S112`); every other rule still runs.
- `UPSTREAM.sha256`: the sha256 of every vendored file here, generated from the pinned clone. A
  test fails on any local edit, addition or removal.

## What is deliberately not vendored
- `skills/databricks-partner-access-inventory/` (the 19th skill, added by upstream #1 on
  2026-12-18, the day the spec counted 18). It is out of #181's scope, not banned: it is a new
  workflow (an access-inventory workbook for PE) whose place in the tracks PE has not decided.
  Its `.xlsx` sample is a data file, like the image assets in `skills/databricks/`, so the same
  open Marketplace question applies (see "Non-text files" in `skills/databricks/VENDORED.md`). To
  add it, copy the folder, add it to a track in `backend/codaf/skills/partner.py`, regenerate
  `UPSTREAM.sha256` and update the tests.
- `skills/odbc/` (holds only `authentication.md`, no `SKILL.md`), the root `SKILL.md`, `install.sh`,
  `examples/`, `prompts/`, `.cursor*`, `.claude-plugin/` and the MCP server (`server.py`,
  `cache.py`, `config.py`, `tools/skills.py`, `tools/examples.py`). PartyFact does not run an MCP
  server for this; the main agent's Skills MCP is a later issue (A2).

## Where the files go
- Workers: `prepare_worker` unpacks a track's skills (all 18 for a run with no track, such as
  most runs started from chat, #334), together with the Databricks agent skills
  every worker gets (`skills/databricks/VENDORED.md`), into `~/.claude/skills/<skill>/` (Claude
  Code) and `~/.agents/skills/<skill>/` (Codex) as `sandbox-agent`. That bootstrap copy is the
  install. The track to skills mapping is in `backend/codaf/skills/partner.py`, the archive in
  `backend/codaf/skills/archive.py`.
- The Marketplace audit scans every file under `backend/codaf`. The skill texts contain the strings
  it bans there (they document the public `databricks-cli` OAuth client and the `all-apis` scope),
  which is why they live here, outside `backend/codaf`. `validator.py` contains none of them.

## Re-sync recipe
Treat upstream as untrusted data: never run its `install.sh`, scripts or package hooks.

```bash
D=$(mktemp -d /tmp/pf-devkit-XXXXXX)            # a NEW empty directory, outside this repo
GIT_TERMINAL_PROMPT=0 GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 \
  git -c core.hooksPath=/dev/null -c credential.helper= \
      -c protocol.allow=never -c protocol.https.allow=always \
      clone --depth 1 --no-recurse-submodules \
      https://github.com/databricks-solutions/partner-ai-dev-kit.git "$D/src"
PIN=<the commit you mean to pin>
stop() { echo "STOP: $1"; exit 1; }
test "$(git -C "$D/src" rev-parse HEAD)" = "$PIN" || stop "HEAD is not $PIN"
test -z "$(find "$D/src/skills" "$D/src/mcp" -type l)" || stop "symlinks"
test -z "$(find "$D/src/skills" -type f -perm -u+x)" || stop "executables"
diff "$D/src/LICENSE.md" skills/partner/LICENSE.md || stop "the licence changed"
```

Then, from the repo root:
1. For each skill above, replace `skills/partner/<skill>/` with `"$D/src/skills/<skill>/"`
   (regular files, mode 0644).
2. Copy `LICENSE.md` and `NOTICE.txt` into `skills/partner/` and `backend/codaf/evidence/pwaf/`.
3. Rebuild `validator.py`: keep its six header lines (update the SHA), then append
   `"$D/src/mcp/tools/validator.py"` unchanged. Record `sha256sum "$D/src/mcp/tools/validator.py"`
   above and in `tests/test_worker_skills_181.py`.
4. Regenerate the manifest from the clone, never from the local copy:
   `(cd "$D/src/skills" && find <the 18 skills> -type f | sort | xargs sha256sum;
   cd "$D/src" && sha256sum LICENSE.md NOTICE.txt) > skills/partner/UPSTREAM.sha256`.
5. Update the commit row above and the pin in `tests/test_worker_skills_181.py`, then run
   `uv run --no-sync pytest -q tests/test_worker_skills_181.py tests/test_evidence_pack_181.py`
   and the Marketplace audit.
6. `rm -rf "$D"`.
