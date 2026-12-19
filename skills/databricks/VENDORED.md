# Vendored: Databricks agent skills

The 39 skills of the `databricks` Claude Code plugin, copied flat and pinned from the public repo
[`databricks/databricks-agent-skills`](https://github.com/databricks/databricks-agent-skills)
(issue #181, owner direction 2026-12-19: every skill ships in the build, nothing is downloaded at
runtime). Every worker Sandbox gets all of them, whatever the run's track.

| | |
|---|---|
| Tag | `v0.2.73` ("chore(release): v0.2.73", 2026-12-18) |
| Commit | `be3d63652d5eb42da856acd925858cec15d5d089` |
| Source folder | `plugins/databricks/claude/skills/` (identical to the repo's root `skills/` at this tag) |
| Licence | Databricks License (`LICENSE`, plugin.json `LicenseRef-Databricks`), plus `NOTICE`. Both are copied unchanged here. |

## Licence conditions we follow
The Databricks License (the same terms as the Partner AI Dev-Kit, `skills/partner/VENDORED.md`)
allows copying and redistributing the files **only for use within or connecting to the Databricks
Services**. PartyFact is a Databricks App and the skills run in Databricks Sandboxes. We ship
`LICENSE` and `NOTICE` with the files and change none of them. `NOTICE` also covers the
Apache-2.0 MLflow-derived files under `databricks-mlflow-evaluation/references/` and
`databricks-mlflow-tracing/references/`, whose own `LICENSE` copies are vendored with them. This
repo's MIT licence does not cover these files.

## What is and is not vendored
- Vendored: every folder in `plugins/databricks/claude/skills/`, byte-for-byte (regular files only;
  the tag has no symlinks).
- Not vendored: the plugin's `hooks/` and `commands/`, the other harness plugins
  (`antigravity`, `codex`, `copilot`, `cursor`), `rules/`, `experimental/`, `metaplugin/` and
  the repo tooling.
- Upstream installers are not used. The PartyFact bootstrap copy is the install: `prepare_worker`
  unpacks these skills as `sandbox-agent` into `~/.claude/skills/<skill>/` and
  `~/.agents/skills/<skill>/` (`backend/codaf/skills/archive.py`). The Partner AI Dev-Kit's
  `install.sh` is not used either (it nests skills one level too deep and aborts on
  `cp -r rules`).

## Versions
- The local Claude Code plugin cache labelled `0.2.28` (claude-plugins-official) is **not** the
  repo's tag `v0.2.28`: its `databricks-zerobus-ingest` differs and it has
  `databricks-ai-runtime`, which the tag lacks. We pin a real release tag instead.
- Between that cache and `v0.2.73`, upstream removed `databricks-agent-bricks` (its legacy Knowledge
  Assistant and Supervisor guidance now lives in `databricks-genie-agents`,
  `references/legacy-ka-supervisor.md`) and added `databricks-genie-agents-geospatial`,
  `databricks-genie-migrate`, `databricks-lakeflow-connect-saas`, `databricks-mlflow-tracing`,
  `databricks-sandbox` and `databricks-serverless-migration-api`.

## Marketplace audit
The audit bans `all-apis`, `databricks-cli` and token-create strings under `backend/codaf` only.
Several skills document the CLI and its OAuth client, which is fine here because `skills/` is
outside `backend/codaf`. The staged-tree checks (internal proxy hosts, Night Owl) pass on these
files. The `.py` and `.sh` files are skill examples the agent may read or run inside its Sandbox;
the app never imports or runs them, and ruff and pytest do not collect `skills/`.

## Re-sync recipe
Treat upstream as untrusted data: never run its scripts, installers or hooks.

```bash
D=$(mktemp -d /tmp/pf-dbskills-XXXXXX)          # a NEW empty directory, outside this repo
TAG=v0.2.73                                      # the release tag to pin
GIT_TERMINAL_PROMPT=0 GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 \
  git -c core.hooksPath=/dev/null -c credential.helper= \
      -c protocol.allow=never -c protocol.https.allow=always \
      clone --depth 1 --branch "$TAG" --no-recurse-submodules \
      https://github.com/databricks/databricks-agent-skills.git "$D/src"
git -C "$D/src" log -1 --format='%H %cI'        # the new commit
find "$D/src/plugins/databricks/claude/skills" -type l   # must print nothing
diff "$D/src/LICENSE" skills/databricks/LICENSE           # stop if the licence changed
```

Then, from the repo root:
1. `rm -rf skills/databricks/databricks-*` and copy every folder of
   `"$D/src/plugins/databricks/claude/skills/"` into `skills/databricks/` (regular files, 0644).
2. Copy `LICENSE` and `NOTICE` from the plugin folder.
3. Update `ALL_DATABRICKS_SKILLS` in `backend/codaf/skills/databricks.py`, the table above and the
   pin in `tests/test_worker_skills_181.py`.
4. Run `uv run --no-sync pytest -q tests/test_worker_skills_181.py` (it fails on a name clash
   with a partner skill) and the Marketplace audit.
5. `rm -rf "$D"`.
