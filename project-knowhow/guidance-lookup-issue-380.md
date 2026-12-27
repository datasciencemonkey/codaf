---
description: Guidance lookup (#380) - what httpx does with redirects, cookies and compressed bodies when the page is hostile, what the docs pages hide, and what registering the tool must watch for.
---
# Guidance lookup (#380)

Code: `backend/codaf/agentbricks/guidance.py`. Tests: `tests/test_guidance_lookup_w12.py` (fake HTTP transport). Seen live on 2026-12-27.

- **httpx parses a redirect's `Location` even with `follow_redirects=False`**, to fill `next_request`. A bad one raises `httpx.InvalidURL`, which is not an `httpx.HTTPError`, so catch it by name.
- **One `AsyncClient` keeps cookies between requests.** `isvpartners.databricks.com` sets one on every answer. Use a new client for each hop to send none.
- **A size cap on `aiter_bytes()` is checked after unpacking**, so one small compressed chunk can fill memory first. Ask for `identity` and refuse any other `Content-Encoding`. Both sites honour it.
- **Match the whole address with one pattern** instead of parsing it and checking parts: two parsers can disagree about the host.
- **`html.parser` calls `handle_startendtag` for `<script/>`**, but a browser opens a script there. Treat it as a start tag, except on `svg` and `math`.
- **The docs put closed tabs in `<div role=tabpanel hidden>`** (for example the CLI and API variants of one step). They are kept, because a reader can open them. All other `hidden` content is dropped.
- **Partner pages need `.md`** at the end of the path; the checklists link to the same pages without it.
- **Before registering the tool:** the default tool result cap is 8 KiB (`cap_tool_result`) and cuts the end, so it would remove the closing DATA marker. Shorten the text before it is delimited, or raise the cap for this tool.
