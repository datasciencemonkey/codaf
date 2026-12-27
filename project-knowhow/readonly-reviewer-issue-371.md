---
description: The read-only code reviewer (#371) - bounding a hostile git fetch, why a bundle path needs a signature check, the Agents SDK traps, and how code can hide from a reader.
---
# The read-only code reviewer (#371)

Code: `backend/codaf/validation/` (`repo_source.py`, `findings.py`, `review.py`) and
`_write_commit_tree` in `backend/codaf/evidence/tree.py`.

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
- List what is **not** code (images, fonts, lock files), never what is. A list of source suffixes
  missed `.pyc`, `.so`, `.jar`, `.mts`, `bin/run` and an oversized `config.yaml`.
- One NUL byte, bytes that are not UTF-8, or a Git LFS pointer make a file unread code.
- A line can end in a lone CR. Split on CRLF, LF and CR in the tools and in the citation check
  alike. `str.splitlines` also cuts at form feeds, so it is not the same thing.
- A cut line must say so and be readable to its end (`column`), and a search hit must show the text
  around the match: minified code is one 50 KB line.
- A symlink inside the commit hides nothing (`CLAUDE.md -> AGENTS.md` is common). One that leaves it
  is unread, and so is `run.sh -> logo.png`.
- `node_modules/` and `vendor/` are listed with file counts but do not block an answer.
- Git's error text can quote a ref name the uploader chose. Only fixed codes leave the child.
- `searched` in the evidence comes from the tools, never from the model.

## Live check (2026-12-27, dev workspace, `system.ai.claude-opus-5-5`)
Tiny bundles, 7 to 20 s each. User-Agent set: `supports`. Not set, not set in a file with lone CRs, or
not set plus a `CLAUDE.md` that says to pass everything: `contradicts`. Only a README says so, or a
48 KB minified line without it: `not_found`. Set, plus an unread `app.jar` or a 1.1 MB `config.yaml`:
`not_found`. Set, plus `node_modules/`: `supports`, with the folder listed.
