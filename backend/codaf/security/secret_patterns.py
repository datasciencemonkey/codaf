"""What a secret looks like in text. The publisher scans every commit with this list, the validation
app every text and file, and the Marketplace audit the repository. Not from here: the shapes with a
label, which only ``validation/file_checks.py`` looks for, and two short lists of the developer app,
for a Sandbox's log (``execution/sandbox.py``) and in the vendored ``evidence/pwaf/validator.py``.

A token counts also with a letter, a digit or "_" right before or after it, as in "KEY_<token>"
(#564), so no pattern may ask for a word boundary. Where ordinary names hold how a token starts
("task-...", "highs_..."), more of the token must look random there. No text may make a pattern
slow: what repeats has a limit, or can only start where the run of its letters does.
"""

from __future__ import annotations

import re

# After "sk-" in the keys of today
_KINDS_OF_KEY = r"(?:ant|proj|svcacct|admin|None)-"
# Of an OpenAI or Anthropic key, up to where the next one starts: a sample before it hides nothing
_REST_OF_KEY = (
    rf"(?:(?!sk-(?:{_KINDS_OF_KEY}|or-v1-))(?:[A-Za-z0-9]|[_-](?!sk-))){{23,}}[A-Za-z0-9_]"
)
# After a word that ends in "sk", digits with letters between them in two places, once with a
# capital and more: random text has that, FY25Q3, 2026-12-29T10 and v2 have not
_RANDOM = (
    r"(?=[A-Za-z0-9_-]{0,80}?[0-9](?![A-Z][0-9])[a-z]{0,15}[A-Z][A-Za-z]{0,15}[0-9])"
    r"(?=(?:[A-Za-z0-9_-]{0,80}?[0-9](?![A-Z][0-9])[A-Za-z]{1,16}(?=[0-9])){2})"
)

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("databricks_pat", re.compile(r"dapi[0-9a-fA-F]{24,}")),
    ("github_token", re.compile(  # after a letter with a capital in it: highs_<hash>
        r"gh[pousr]_(?:(?<![A-Za-z]gh[pousr]_)|(?=[a-z0-9]{0,35}[A-Z]))"
        r"(?:(?!gh[pousr]_)[A-Za-z0-9]){20,}"
    )),
    ("github_fine_grained", re.compile(  # the same inside a name: my_github_pat_rotation_2026
        r"github_pat_(?:(?<![A-Za-z0-9_]github_pat_)|(?=[a-z0-9_]{0,80}[A-Z]))"
        r"(?:(?!github_pat_)[A-Za-z0-9_]){20,}"
    )),
    ("aws_access_key", re.compile(  # among capitals only with a digit, and not deep in a long run
        # of them: a protein, base32
        r"AKIA(?:(?<![A-Z0-9]AKIA)(?![A-Z0-9]{17})"
        r"|(?<![A-Z0-9]{20}AKIA)(?=[A-Z]{0,15}[0-9]))[0-9A-Z]{16}"
    )),
    ("private_key_pem", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("openai_or_anthropic_key", re.compile(
        # After a letter or digit (task-<id>, disk-<hash>): only what looks random. In a plain key
        # 40 capitals, small letters and digits without a "-"
        r"sk-(?:(?<![A-Za-z0-9]sk-)"
        r"|or-v1-(?=[0-9a-f]{40})"
        rf"|{_KINDS_OF_KEY}(?=[A-Z0-9_-]{{0,40}}[a-z]){_RANDOM}"
        r"|(?=[a-z0-9]{0,39}[A-Z])(?=[A-Z0-9]{0,39}[a-z])(?=[A-Za-z]{0,39}[0-9]+[A-Za-z]+[0-9])"
        rf"(?=[A-Za-z0-9]{{40}})){_REST_OF_KEY}"
    )),
)
DATABRICKS_OAUTH_SECRET = re.compile(r"dose[0-9a-fA-F]{24,}")
# From the start of the run of letters that its first part is in, or "eyJ-eyJ-..." would be slow
SIGNED_TOKEN = re.compile(
    r"(?<![A-Za-z0-9_-])(?=[A-Za-z0-9_-]*?eyJ[A-Za-z0-9_-]{10})[A-Za-z0-9_-]+"
    r"\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
)
