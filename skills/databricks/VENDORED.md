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
Apache-2.0 MLflow-derived files. Its paths are relative to the upstream plugin folder:
`skills/databricks-mlflow-evaluation/references/` there is
`skills/databricks/databricks-mlflow-evaluation/references/` here, and the same holds for
`databricks-mlflow-tracing`. Their own `LICENSE` copies are vendored with them. This
repo's MIT licence does not cover these files.

## What is and is not vendored
- Vendored: every folder in `plugins/databricks/claude/skills/`, byte-for-byte (regular files only,
  mode 0644; the tag has no symlinks). `UPSTREAM.sha256` holds the sha256 of every file,
  generated from the pinned clone, and a test fails on any local edit, addition or removal.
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

## Non-text files (open question for the Marketplace review)
Each skill has `assets/databricks.png` and `assets/databricks.svg` (39 of each; 599,274 bytes
of PNG in all, and the SVGs are plain paths with no script or links), the icons that `agents/openai.yaml` names as `icon_large` and `icon_small` for Codex. They
are images, not executables. We read the build-to rule "no prebuilt binaries" (spec §11) as
executable code, which these are not. They stay byte-for-byte, because the yaml refers to them
and dropping them would make these files differ from upstream. The same reading would cover the
Partner AI Dev-Kit's `.xlsx` sample, which is left out for scope reasons, not for this rule (see
`skills/partner/VENDORED.md`). **Confirm with the Marketplace PM.** This question is not yet in
spec §16 (O1 is the device-code login): add it there as an open item. If images count, drop the
`assets/` folders and the `interface` icon keys, regenerate `UPSTREAM.sha256` and mark those
files modified.

## Marketplace audit
The audit bans `all-apis`, `databricks-cli` and token-create strings under `backend/codaf` only.
Several skills document the CLI and its OAuth client, which is fine here because `skills/` is
outside `backend/codaf`. `skills/**` does ship (the marketplace target does not exclude it).
Spec §11 plans to move the audit to the release-tag tree (`git ls-tree -r <tag>`). If that scan
applies the same core patterns everywhere, these vendored texts (about 20 files name
`databricks-cli`, about 32 `all-apis`) must be treated as data: exempt `skills/databricks/**` and
`skills/partner/**` by path, as the audit already does for `auth/secure_code.py`. Decide that in
the same change. The staged-tree checks (internal proxy hosts, Night Owl) pass on these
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
COMMIT=<the commit the tag must point at>      # a tag can move; check it
stop() { echo "STOP: $1"; exit 1; }
test "$(git -C "$D/src" rev-parse HEAD)" = "$COMMIT" || stop "$TAG is not $COMMIT"
S="$D/src/plugins/databricks/claude/skills"
test -z "$(find "$S" -type l)" || stop "symlinks"
test -z "$(find "$S" -type f -perm -u+x)" || stop "executables"
diff "$D/src/LICENSE" skills/databricks/LICENSE || stop "the licence changed"
```

Then, from the repo root:
1. `rm -rf skills/databricks/databricks-*` and copy every folder of
   `"$D/src/plugins/databricks/claude/skills/"` into `skills/databricks/` (regular files, 0644).
2. Copy `LICENSE` and `NOTICE` from the plugin folder, then regenerate the manifest from the
   clone: `(cd "$S" && find . -type f | sed 's|^\./||' | sort | xargs -d '\n' sha256sum;
   cd .. && sha256sum LICENSE NOTICE) > skills/databricks/UPSTREAM.sha256`.
3. Update `ALL_DATABRICKS_SKILLS` in `backend/codaf/skills/databricks.py`, the table above and the
   pin in `tests/test_worker_skills_181.py`.
4. Run `uv run --no-sync pytest -q tests/test_worker_skills_181.py` (it fails on a name clash
   with a partner skill) and the Marketplace audit.
5. `rm -rf "$D"`.
