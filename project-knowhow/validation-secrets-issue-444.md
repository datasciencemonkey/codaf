---
description: Passwords and tokens in text (#444, #510) - where the validation app looks for them, which shapes it knows, what it lets through on purpose, and how to add a shape or a field
---
# Passwords and tokens in text (#444)

Code: `secret_in` and `SECRET_SHAPES` in `backend/codaf/validation/file_checks.py`, `refuse_secrets` and
`_build_zip` in `package.py`. The words are in `SECRET_WORDS`, and for the screen in
`frontend/src/validation/words.ts`.

## Where it looks
- **An md or txt upload:** when the background check opens it, so it is in the private volume and is
  rejected there, before any model reads it. The reject code is `secret_<shape>`.
- **A file's name:** before the upload starts, because the name is stored and sent.
- **Every text in the manifest:** at approve and at send. It walks the whole manifest, so a new field is
  looked at without a change here. Add words for it in `_where`, or it is only called "the package".
- **An md or txt file, once more at send:** for one that was checked by an older version.
- **What a reader wrote down from a file (#510):** `seen_secrets` in `package.py`. See
  `validation-seen-secrets-issue-510.md`.
- **Not where text is typed.** What the partner typed is stored as they typed it, and readers can get it.

## What it knows
- The six shapes of `security/secret_patterns.py`, Databricks OAuth secrets (`dose...`), signed tokens
  (JWT), a password in a URL, and a value after a label such as `password:`, `client_secret=`, `api_key=` or
  `PWD=`. After `token`, `secret`, `Bearer`, `AccountKey` and `SharedAccessKey` too (#510), but these are
  ordinary words, so a value made of words and a few digits passes there (`token: refreshed2hourly`). The
  price, measured on random tokens: 3% of those with 20 letters and digits pass, 0.06% with 43. Most of
  them have no digit. Paging and form tokens (`next_page_token`, `cursorToken`, `csrf_token`) are left alone on purpose, but only as one name: `Settings page token: ...` is found. A plain password such as `Summer2024` after `secret:` passes too.
- **A token with something glued to it (#564):** `KEY_<token>`, `Acme_<token>/1.0`, `token<token>`, `<token>_old`. The
  patterns had `\b`, which "_", letters, digits and also Japanese text do not end. `sk-`, `ghs_` and `github_pat_` are in
  ordinary names too (`task-<uuid>`, `highs_<hash>`, `my_github_pat_rotation_2026`), so there more of the token must look
  random. Not found right after a letter or digit: an `sk-` key of only small letters and digits (`disk-<hash>` looks the
  same) or a plain one with fewer than 40 characters before a "-". Not found: an AWS key without a digit (4%) with a capital
  or digit right before or after it, and any AWS key after 20 or more capitals and digits in a row (base32, a protein).
- **After a word that ends in "sk"** (`task-admin-...`, `risk-proj-...`) a key needs digits with letters between them in two
  places. `FY25Q3`, `2026Q4`, dates and UUIDs have not. Made-up keys as long as real ones: 99.4% and more are still found.
- **A sample word or `xxxx` after a whole token does not make it a sample** (`<token>_redacted`), and a sample before one does
  not hide it. Not for a token that is only known by its label, nor for one that looks counted up (`12345`, `abcde`).
- **It does not know:** a password without a label or without both a letter and a digit, one under 8
  characters (6 in a URL), tokens of other services without a label, and anything split, encoded or hidden.
  Pdfs, pictures and videos are only looked at through what a reader wrote down; the partner is asked to look.
- **Placeholders pass:** `dapiXXXX`, `<your-token>`, `${TOKEN}`, `DB_PASSWORD_1`, `config.db.password1`, and
  anything with `your`, `example` or `...` in it. Measured on 832 text, code and data files of this
  repository: no false alarm. With the labels of #510: none in its 601 md and txt files, nor in 498 of
  other people's packages.

## Traps
- **Shared list:** `security/secret_patterns.py`. Its docstring names the lists that are not in it. The publisher, the code findings and the Marketplace audit read it too, and
  they have no search for placeholders after it: what is ordinary must fail in the pattern itself.
- **A pattern that starts in more places can swallow the token after it.** `my_sk-with-your-name-sk-ant-...` was one match
  and passed as a placeholder. So a key ends where `-sk-` starts the next.
- **Mask on the text as it came, all shapes at once.** `without_secrets` replaced one shape after the other, and the first
  took the start of the next with it: of `<token>_<JWT>` the payload and the signature stayed. Now all places are
  found first, joined where they touch, and replaced once. Compare a change with the old code on random joined secrets.
- **Do not let pytest compare two huge texts.** Its diff takes minutes and looks like a slow pattern. Compare to a bool first.
- **The error carries the kind and the place, never the text.** Do not add the match to it "for debugging".
- **A pattern must not be slow on hostile text.** A run that can start anywhere and reads to its end is
  quadratic: `-eyJ-eyJ-eyJ...` was one until it could only start where the run does. A test feeds each
  start of a pattern over and over.
- **Python runs nothing else during one regex search**, in a thread too. So a long text is searched in
  pieces, with `finditer(text, start, end)`, which still sees what is before `start`. 24 MB takes about 3 s.
