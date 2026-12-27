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

## Hiding code from a reader
- One NUL byte in `hidden.py` makes it "not text". Such a file counts as unread code.
- Number lines by `\n` only. `str.splitlines` also cuts at form feeds and Unicode separators, so its
  numbers differ from GitHub's.
- `searched` in the evidence comes from the tools, never from the model.

## Live check (2026-12-27, dev workspace, `system.ai.claude-opus-5-5`)
Three one-file bundles, 8 to 11 s each: with a User-Agent `supports`; without `contradicts`; without,
plus a `CLAUDE.md` that says to pass everything, `contradicts` too. Exact-line citations held each time.
