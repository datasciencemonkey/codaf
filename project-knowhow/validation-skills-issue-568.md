---
description: The skill for each partner type that the validation agent gets (#568) - where the files are, how each line is traced to a checklist item and its page, the reference files beside it (#614), why no Sandbox and no skill list gets them, and what the pages say differently from the checklists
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

## Reference files (#614)
- **The depth goes beside SKILL.md, not into it** (owner: "so the context engine is not flooded"). The talk reads only
  SKILL.md (`skill_text`); a pass reads one file with `skill_reference(type, name)`, from the fixed names in
  `REFERENCES` that SKILL.md links at its end (`skill_references`), so a caller's name is never joined as a path. The
  rules are in the module docstring, and the test breaks each once in a made-up folder. On 2027-01-02 connected-isv's
  SKILL.md had 847 of its 900 words, so its list stays short.

## Where they go
- They are not built-in skills: `BUILTIN_SOURCES` and `worker_skill_sources` name their folders, and nothing walks
  `skills/`. So a new folder reaches neither `list_skills` nor a Sandbox by itself. A test holds that, for the bytes of
  every file, reference files too.
- The Marketplace bundle takes them, reference files too, through `skills/**`. They are ours, so there is no `VENDORED.md` or `UPSTREAM.sha256`.

## What the pages say differently (2026-12-29; the skills follow the checklists)
- Two addresses in `connected_isv.v1` name a part that the page no longer has: `#client-credentials-flow` (now
  `#client-credentials-flow-machine-to-machine`) and `#security-recommendations` (now
  `#security-and-lifecycle-recommendations`). The page opens, at its top.
- `connected.telemetry.api` asks for the partner's User-Agent on CLI calls too. The integration patterns page says that the
  CLI's User-Agent cannot be changed.
