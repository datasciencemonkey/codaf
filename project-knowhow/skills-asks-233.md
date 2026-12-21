# Skills backend asks from S5 (#233)

The backend half of the Agent sheet's asks (`floorplan-s5-223.md`, "Backend asks"). Builds on
`skills-mcp-187.md` (what the skills routes enforce) and `floorplan-contract-198.md` (additive
view fields).

## Hidden characters (`skills/bundle.py` `first_hidden`)
- **Rule: everything the review would chip is refused**, so an added skill never reaches the
  Agent sheet with a code point chip. Refused: categories `Cc Cf Co Cn Cs Zl Zp`, plus every
  Default_Ignorable_Code_Point (hardcoded ranges from `DerivedCoreProperties.txt`: Hangul
  fillers, CGJ, Khmer inherent vowels, Mongolian free variation selectors, variation selectors,
  tags). Allowed: tab, LF, CR only as part of CRLF, and U+FE0E/U+FE0F that present the
  character before them (`_presents_previous`).
- **The presentation exemption is a subset of the browser's, on purpose (#233 review).** The
  sheet's `presentsPrevious` lets a selector follow any digit, `#`, `*`, or any character in
  U+2000-U+32FF (curly quotes, dashes, hiragana) and anything from U+1F000. That is a covert
  channel of about 1.6 bits on every heading, bullet and quote, and the review shows nothing.
  The server allows it only after a symbol (`So`/`Sm`) in those ranges up to U+1FAFF, after
  five listed non-symbol bases (U+203C, U+2049, U+2139, U+3030, U+303D; from
  `emoji-variation-sequences.txt`), or after `#`/`*`/a digit when U+20E3 follows (a keycap).
  Narrower is safe, because the server refuses what the browser would not chip. Never make it
  wider than the browser's.
- **Stricter than #187, on purpose.** ZWJ, any BOM (a leading one too), a lone CR, form feed and
  U+2028/2029 were accepted, and the review showed them as chips. Emoji ZWJ sequences
  (U+1F469 U+200D U+1F4BB) and BOM-prefixed files are now refused. A SKILL.md with a BOM was already refused,
  because its first line is not `---`. The error names the code point and line:
  `notes.md contains a hidden character (U+FE01 on line 3)`.
- **Parity, measured.** Copy `agentSheetText.ts` and `approvalText.ts` to a temp dir, add
  `.ts` to the relative import and drop the type-only imports. Then run
  `node --experimental-strip-types` (Node 24) to record which of the 1,112,064 code points
  `revealFile("a" + ch + "b")` and `revealFile("\u2764" + ch + "b")` chip, and compare with
  `first_hidden`. Result: **0 chipped but accepted**. 15,142 are refused but not chipped: the
  Arabic number signs (`Cf`, which render), the Mongolian selectors, and characters unassigned in
  Python 3.11's Unicode 14.0 but assigned in Node's ICU. One consequence: emoji newer than
  Unicode 14 are refused on 3.11, as before.
- **Two paths that skipped the raw-text check.** (1) A YAML escape (`description: "\ufe01"`) is
  ASCII in the file and hidden only in the parsed value. In review mode `_check_parsed` walks
  every parsed key and string value, iteratively, at any depth. Agents read more frontmatter
  keys than name and description, and the review found a Unicode-tag payload under `metadata:`.
  `_clean_untrusted` still checks the description in both modes; every vendored description
  passes. `Cs` is in the set because PyYAML turns `"\ud800"` into a lone surrogate, which
  psycopg cannot store: the add route used to answer 500.
  (2) An image branch that returned after the magic bytes: `GIF89a…` can be valid UTF-8, and
  `get_addition` then served it as text. Now `shown_text(data)` (strict UTF-8, or None) is the
  one predicate. `get_addition` serves exactly those files as text, and `_check_content`
  text-checks exactly those files, whatever their suffix.
- **Re-validation applies the new rule to old rows.** `claim_for_publish` and
  `published_worker_skills` re-run `validate_bundle`. A pending row that no longer passes fails
  on approve with the reason. A published one is left out of worker archives with a warning log
  ("Added skill <name> left out of worker archives: <reason>"). Known gap: the view still lists
  it `in_use`, because its contents are not read for the list. Remove it and add it again.
- **Pitfall when writing these tests:** the agent tools may turn a typed `\u200d` into the real
  character. Write test strings as ASCII escapes, and check with ``grep -nP "[^\x00-\x7F]"``.

## The bundle hash the browser re-computes
- `SkillBundle.sha256` = sha256 over `path NUL sha256(bytes)` in `sorted()` path order. The
  browser does the same with `TextEncoder` over the shown text. This is lossless: strict UTF-8
  decode, ASCII paths, and JSON in both directions.
- `SkillFile.sha256` is computed in `get_addition` from the **stored** bytes (only while
  pending, when `contents` is selected), the bytes `claim_for_publish` re-hashes. It is set
  **only for files not served as text** (images) and null for shown text, so the browser must
  hash what it displays itself.
  `test_the_browsers_recipe_reproduces_bundle_sha256_from_the_view` replays that recipe from
  `/api/agent` with non-ASCII text, CRLF and a PNG. The legacy `GET /api/skills/additions/{id}`
  JSON carries the same `sha256` key in each `files` entry while pending.

## Lists
- `store.list_additions` returns the newest `MAX_LISTED_ADDITIONS` (50) **plus every published
  row**, through a `ROW_NUMBER()` subquery. There is one published row per name, because
  `finish_addition` supersedes the others. Workers load every published row, so the list must
  show them all. The legacy Skills page gets the same fix.
- Pending reviews come from `store.pending_additions(conn, owner, limit)`, which returns the
  newest `limit` ids plus `COUNT(*) OVER ()`. The window function runs before `LIMIT`, so the
  count is the total. They no longer come from the newest 50 rows of any status.

## New view fields (all nullable, so additive)
- `BuiltinSkills.failed_reason`: `skills_settings.vendored_detail` while the state is `off` and
  the last publish `failed`. This is app-written text: `UcSkillsError` text (op, HTTP status,
  checked error code) or an exception type name.
- `SkillsLocation.default_catalog`: `default_catalog()`, read only when signed in and no catalog
  is saved. That keeps it to one UC call per read in either state. Null once saved; the saved
  catalog is the prefill.
- `SkillsLocation.list_failed_reason`: "Couldn't read the skills in `<catalog>.<schema>`. Try
  again." on any list failure except a 404 (no schema: none, as the legacy page treats it). It is
  null when the read was not tried: signed out (`blocked_reason` says so) or no catalog saved.
  Not taken from the review: matching only `SCHEMA_DOES_NOT_EXIST`, because the live code for
  listing under a missing schema is unverified (FakeUc assumes it). Saving the catalog creates
  the schema, so a 404 means it was deleted out of band.
- `AgentView.pending_total`, `AgentView.max_upload_bytes` (`MAX_ARCHIVE_BYTES`, the .zip cap; a
  lone SKILL.md is also held to 64 KiB). The oversized-archive error said "over 0 MiB" (integer
  division); it now says "over 700 KiB".
- `PreferenceView.pref_key`, and `scope` (`all_repos` or `one_repo`). A `one_repo` with
  `scope_repo` null is a factory preference whose repo is no longer known.

## Frontend follow-ups (fe lane)
- `npm run api:gen`, then fill the new fields in `agent.fake.ts` (the fake validation tolerates
  missing nullable keys until then).
- `checkShownBundle`: for an unshown image, use `files[].sha256` and verify instead of
  returning `unshown`. Keep hashing shown text locally.
- `AddSkill`: read `max_upload_bytes` instead of the hardcoded 700 KiB.
- `SkillList`: treat `skills_location.list_failed_reason` as unread (dash plus the words).
- `SkillsLocation`: prefill from `default_catalog`.
- Show `builtin.failed_reason` with "Couldn't turn on built-in skills".
- Show "N more waiting" from `pending_total`.
- `LearnedList`: show `pref_key`, and use `scope` rather than `scope_repo ?? "All repos"`.
- `revealFile` stays the browser's own defence. With the server refusing every chip, an accepted
  skill should show none. Optionally, narrow `presentsPrevious` to the server's
  `_presents_previous`, so the review also chips what the server now refuses.
