---
description: The skill for each partner type that the validation agent gets (#568) - where the files are, how each line is traced to a checklist item and its page, why no Sandbox and no skill list gets them, and what the pages say differently from the checklists
---
# One skill for each partner type (#568)

Files: `skills/validation/{first-talk,connected-isv,built-on,mcp,opensharing}/SKILL.md`. Read with
`skill_text(partner_type)` in `backend/codaf/validation/interview_skills.py`; `None` gives `first-talk`.
Tests: `tests/test_validation_skills_568.py`.

## Changing one
- **Each line of "to show" has one checklist item id and that item's `source_url`,** exactly. A new checklist version
  with another id or address fails the test until the skill follows.
- **What has no source goes under "Our own advice", the last part.** The words partners use are there, with the ids of the
  yes/no questions.
- **No verdict words** (must, required, score, points, passes). The checklist says what counts, so a skill cannot
  disagree with it.
- What stands under "In the video" has `demo` in the item's `proof`, and "In the diagram" has `diagram`.
- At most 900 words, frontmatter included. The one for connected products has 45 items and 26 questions in that.

## Where they go
- They are not built-in skills: `BUILTIN_SOURCES` and `worker_skill_sources` name their folders, and nothing walks
  `skills/`. So a new folder reaches neither `list_skills` nor a Sandbox by itself. A test holds that.
- The Marketplace bundle takes them through `skills/**`. They are ours, so there is no `VENDORED.md` or `UPSTREAM.sha256`.

## What the pages say differently (2026-12-29; the skills follow the checklists)
- Two addresses in `connected_isv.v1` name a part that the page no longer has: `#client-credentials-flow` (now
  `#client-credentials-flow-machine-to-machine`) and `#security-recommendations` (now
  `#security-and-lifecycle-recommendations`). The page opens, at its top.
- `connected.telemetry.api` asks for the partner's User-Agent on CLI calls too. The integration patterns page says that the
  CLI's User-Agent cannot be changed.
