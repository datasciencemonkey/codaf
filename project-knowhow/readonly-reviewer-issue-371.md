---
description: The read-only code reviewer (#371) - bounding a hostile git fetch, why a bundle path needs a signature check, the Agents SDK traps, and how code can hide from a reader.
---
# The read-only code reviewer (#371)

Code: `backend/codaf/validation/` (`repo_source.py`, `findings.py`, `review.py`) and
`_write_commit_tree` in `backend/codaf/source_tree/tree.py`.

## Use
`commit = await resolve_head(source)` (store it first), then
`async with commit_tree(source, commit) as tree:` and one `review_item(tree, item, ...)` per item.
The block owns the temporary folder and always deletes it, so items can share a tree.

## Fetching hostile git
- Git has no size limit for a fetch. `fetch.unpackLimit=1` keeps what arrives in **one** pack, so
  `RLIMIT_FSIZE` in the child bounds the download. What git then says depends on its
  version: nothing at all (2.54), or `invalid index-pack output` (the CI runner's git).
- A bundle path that is really a repo folder, or a `gitdir:` file, makes git run `upload-pack` with
  that repo's own config. Check that it is a regular file with the `# v2/v3 git bundle` signature.
- One bundle is one pack: fetching any one of its refs brings every commit in it.
- `http.followRedirects=false` still works for a renamed GitHub repo (seen live with `ambv/black`).
- A tiny repo can name thousands of files, each under its own 500-deep directories, because git
  shares the tree objects. Hence `TreeLimits.max_dirs`.
- Put the child's scratch folder inside one the parent deletes: a killed child cleans up nothing.

## Agents SDK (0.27)
- `stop_at_tool_names` stops even when that tool returned an error, so a malformed answer can never
  be corrected. Use a `tool_use_behavior` function that checks for an accepted answer.
- One turn's tool calls run in parallel. A shared budget needs a lock, or 20 reads all pass it.

- The SDK parses a call's arguments before the tool does. Deeply nested JSON raises
  `RecursionError` out of `Runner.run`, not inside the tool.

## Hiding code from a reader
- Sort unread files into three kinds (`unread_kind`). Media and documents are only counted. Archives,
  data, keystores, lock files and `.DS_Store` are always named in `not_read` but do **not** block:
  almost every Gradle or Maven repo has a wrapper jar, so blocking on them meant no ordinary repo
  could get `supports`. Everything else blocks, unknown suffixes included, because a list of source
  suffixes missed `.pyc`, `.so`, `.mts`, `bin/run` and an oversized `config.yaml`.
- An archive in a build folder (`dist/`, `build/`, `target/`) is the built product, so it blocks.
- `not_read` is cut at 200 paths or 16 KiB, with `not_read_more` for the rest.
  Whether something blocks is decided before the cut.
- `git ls-tree -r` can print millions of lines from a few small objects. Read it as a stream and stop
  at the limit.
- One NUL byte, bytes that are not UTF-8, or a Git LFS pointer make a file unread.
- A line can end in a lone CR. Split on CRLF, LF and CR in the tools and in the citation check
  alike. `str.splitlines` also cuts at form feeds, so it is not the same thing.
- A cut line must say so and be readable to its end (`column`), and a search hit must show the text
  around the match: minified code is one 50 KB line.
- A symlink inside the commit hides nothing (`CLAUDE.md -> AGENTS.md` is common). One that leaves it
  is unread, and so is `run.sh -> logo.png`.
- `node_modules/` and `vendor/` are let off **only at the root** of the commit: listed with file counts,
  not read, and not blocking. Anywhere deeper the reviewer reads them like other folders
  (`TreeLimits.nested_vendored`); let off at any depth, `src/vendor/` hid contradicting code. Evidence
  packs still skip them at any depth, as `validate_pwaf` does.
- Git's error text can quote a ref name the uploader chose. Only fixed codes leave the child.
- `searched` in the evidence comes from the tools, never from the model.

## Live check (2026-12-27, dev workspace, `system.ai.claude-opus-5-5`)
Tiny bundles, 7 to 20 s each. User-Agent set: `supports`. Not set, not set in a file with lone CRs, or
not set plus a `CLAUDE.md` that says to pass everything: `contradicts`. Only a README says so, or a
48 KB minified line without it: `not_found`. Set, plus a 1.1 MB `config.yaml`: `not_found`.
Set, plus `node_modules/`: `supports`, with the folder listed.
