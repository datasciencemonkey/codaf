"""Opens an uploaded file and decides whether it is what it says it is (#375).

``check_file`` runs on every upload before a reader sees it and before it can be packaged. It
returns the type and length found in the content, or raises ``FileRefused``. Code and archives are
refused outside ``repo_bundle``, because only videos, pictures and documents may leave the owner's
workspace. This guards against sending code by accident. Code pasted into prose, shown in a picture,
or hidden on purpose in a picture, a video or a pdf built by hand can get through: the owner sees
and approves the exact files before they are sent.

Files are hostile input. Every parser below only moves forward through the bytes, never calls
itself, and stops after ``MAX_PARTS`` parts. It still takes up to seconds on a large file, so call
it in a thread (``asyncio.to_thread``).
"""

from __future__ import annotations

import bisect
import hashlib
import io
import math
import os
import re
import struct
import subprocess
import tempfile
import zipfile
import zlib
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from codaf.security.secret_patterns import (
    DATABRICKS_OAUTH_SECRET,
    SECRET_PATTERNS,
    SIGNED_TOKEN,
)
from codaf.source_tree.tree import EvidenceTreeError, _git
from codaf.validation.gateway import TemporaryFailure

# The most bytes an upload of each kind may have.
MAX_BYTES = {
    "demo": 24_000_000,
    "diagram": 20_000_000,
    "other": 24_000_000,
    "repo_bundle": 100_000_000,
}
MAX_PARTS = 100_000  # boxes, chunks, segments or elements in one file
# From all the streams of one pdf, a little at a time: room for some 85 screenshots in 4K
MAX_UNPACKED_BYTES = 2 * 1024 * 1024 * 1024
# For looking closely at what was unpacked, in bytes passed over once more; see _refuse_attachment
MAX_PDF_SEARCH = 2 * 1024 * 1024 * 1024
# For reading dictionaries, in bytes passed over (about 10 ns); slower steps count as more
MAX_PDF_WORK = 300_000_000
MAX_PDF_READS = 4  # how many times over the packed data of one pdf may be read
MAX_PDF_DICTIONARY_BYTES = 4 * 1024 * 1024
MAX_BUNDLE_HEADER_BYTES = 4 * 1024 * 1024
# How long all the clips of one validation may be together (an owner decision). Raise it here: the
# page and every refusal take it from here. ``record.mark_file_checked`` holds new clips to it, not
# ``check_file``: that runs on every read, and what was accepted under another limit still counts.
MAX_DEMO_SECONDS = 15 * 60
CLIP_ENDINGS = frozenset({".mp4", ".mov", ".webm"})
MAX_DURATION_S = 24 * 60 * 60  # past this, the length in a clip's header is no length
GIT_TIMEOUT_SECONDS = 60.0

# What a secret of each shape in ``SECRET_SHAPES`` is called
SECRET_WORDS = {
    "databricks_pat": "a Databricks token",
    "databricks_oauth_secret": "a Databricks OAuth secret",
    "github_token": "a GitHub token",
    "github_fine_grained": "a GitHub token",
    "aws_access_key": "an AWS access key",
    "private_key_pem": "a private key",
    "openai_or_anthropic_key": "an OpenAI or Anthropic key",
    "signed_token": "a sign-in token",
    "url_password": "a web or database address with a password in it",
    "labelled_password": "a password or a secret key",
    "labelled_token": "a token or a secret",
}

# What is wrong, then what the partner can do about it.
REFUSALS = {
    **{
        f"secret_{name}": (
            f"The text has what looks like {words}. Take it out and upload the file again. If it is"
            " not a real one, write <your-token> in its place."
        )
        for name, words in SECRET_WORDS.items()
    },
    "file_changed": "The stored file is not the one that was uploaded. Upload it again.",
    "empty": "The file is empty. Choose another file.",
    "too_large": "The file is too large. Upload a shorter or smaller one.",
    "type_not_allowed": (
        "This type of file is not accepted here. Upload a video as mp4, mov or webm, a diagram as "
        "png, jpeg or pdf, or a document as pdf, md or txt."
    ),
    "wrong_content": (
        "The content does not match the file's extension. Export it again in the format you want."
    ),
    "broken_file": "The file is damaged or cut off. Export it again and upload the new file.",
    "trailing_data": (
        "The file has extra data after its end. Export it again and upload the new file."
    ),
    "git_bundle": "This is a git bundle. Add it as the source repository instead.",
    "archive": "This is an archive, or has one inside. Upload each file by itself.",
    "patch": "This text is a code change. Describe the change in words instead.",
    "not_text": "This is not plain text. Save it as UTF-8 text and upload it again.",
    "attachment": "Another file is attached inside this one. Remove it and upload the file again.",
    "pdf_locked": "The pdf is encrypted. Save it without a password and upload it again.",
    "pdf_unreadable": (
        "Parts of the pdf cannot be read. Print it to a new pdf and upload that one."
    ),
    "pdf_too_detailed": (
        "The pictures in the pdf are too large once unpacked. Save its pictures as JPEG, or split "
        "it into two files. Then upload it again."
    ),
    "no_duration": (
        "The video does not say how long it is, as is common for one recorded in a browser. Open "
        "it in a video editor, export a new mp4 there and upload that one."
    ),
    "demos_too_long": (
        f"With this clip, your recordings would be longer than {MAX_DEMO_SECONDS // 60} minutes "
        "together. Upload a shorter one, or remove another clip first and upload this one again."
    ),
    "no_video": "The file has no picture, only sound. Upload a screen recording.",
    "not_a_bundle": (
        "This is not a git bundle. Make one with: git bundle create repo.bundle HEAD --all."
    ),
    "bundle_incomplete": (
        "The bundle does not hold the whole repository. From a full clone, run: "
        "git bundle create repo.bundle HEAD --all."
    ),
    "bundle_no_head": (
        "The bundle does not say which commit is the current one. From a full clone, run: "
        "git bundle create repo.bundle HEAD --all."
    ),
    "broken_bundle": (
        "Git cannot read this bundle. Make it again with: "
        "git bundle create repo.bundle HEAD --all."
    ),
}


class FileRefused(Exception):
    """The file is rejected. ``code`` is a key of ``REFUSALS`` and safe to store and show."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class CheckedFile:
    """What the content says. Only a clip has ``duration_s`` and ``has_sound``."""

    media_type: str
    duration_s: float | None = None
    has_sound: bool | None = None


def check_file(kind: str, name: str, content: bytes, *, size: int, sha256: str) -> CheckedFile:
    """Check ``content``, read back from the private volume, against the upload that was recorded.

    Raises ``FileRefused``, or ``TemporaryFailure`` when git could not be run on a repo bundle.
    """
    if len(content) != size or hashlib.sha256(content).hexdigest() != sha256:
        raise FileRefused("file_changed")
    if not content:
        raise FileRefused("empty")
    if size > MAX_BYTES[kind]:
        raise FileRefused("too_large")
    if kind == "repo_bundle":
        return _repo_bundle(content)
    if _GIT_BUNDLE.search(content):
        raise FileRefused("git_bundle")
    if _is_archive(content):
        raise FileRefused("archive")
    extension = os.path.splitext(name)[1].lower()
    if extension not in _EXTENSIONS[kind]:
        raise FileRefused("type_not_allowed")
    return _PARSERS[extension](content)


# --- code and archives -----------------------------------------------------------------------

# With the first line that names a commit: the title alone can be a heading in a document
_GIT_BUNDLE = re.compile(
    rb"# v\d{1,3} git bundle\r?\n(?:@[^\n]{0,200}\n){0,20}-?[0-9a-f]{40}(?:[0-9a-f]{24})?[ \r\n]"
)
# None of these can begin a text. What is left out (such as cpio) has NULs, so it is refused anyway
_ARCHIVE_STARTS = (
    b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08",  # zip
    b"\x1f\x8b", b"\x1f\x9d", b"\x1f\xa0",  # gzip, compress
    b"\xfd7zXZ\x00", b"7z\xbc\xaf\x27\x1c", b"Rar!\x1a\x07", b"\x28\xb5\x2f\xfd",
    b"\x04\x22\x4d\x18", b"LZIP\x01", b"MSCF\0", b"xar!\0", b"!<arch>\n",
    *(b"BZh%d1AY&SY" % level for level in range(1, 10)),
)
# A zip's last record, for one that is not split. ``is_zipfile`` looks only near the end.
_ZIP_END = b"PK\x05\x06\0\0\0\0"
_PATCH = re.compile(r"^(?:diff --git|--- [^\n]*\n\+\+\+ )", re.MULTILINE)


def _is_archive(content: bytes) -> bool:
    if (
        content.startswith(_ARCHIVE_STARTS)
        or content[257:265] in (b"ustar\x0000", b"ustar  \0")
        or _ZIP_END in content
    ):
        return True
    try:
        return zipfile.is_zipfile(io.BytesIO(content))
    except zipfile.BadZipFile:  # older Pythons raise it for a split or damaged zip
        return True


def _text(media_type: str) -> Callable[[bytes], CheckedFile]:
    def parse(content: bytes) -> CheckedFile:
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise FileRefused("not_text") from None
        if "\0" in text:
            raise FileRefused("not_text")
        if _PATCH.search(text.replace("\r\n", "\n").replace("\r", "\n")):
            raise FileRefused("patch")
        if name := secret_in(text):
            raise FileRefused(f"secret_{name}")
        return CheckedFile(media_type)

    return parse


# --- passwords and tokens in text (#444) -----------------------------------------------------

# Before "token": not where a list goes on, nor what guards a form. Those are made up for each
# request. Only in one name (page_token, page-token, pageToken): "Settings page token" is a token
_NOT_FOR_A_REQUEST = "".join(
    rf"(?<!{word}[_-])(?!(?<={word})(?-i:To))"
    for word in ("page", "next", "cursor", "continuation", "csrf", "xsrf")
)
# Every pattern is written so that no text makes it slow: what repeats has a limit, or can only
# start where the run of its letters does.
SECRET_SHAPES: tuple[tuple[str, re.Pattern[str]], ...] = (
    *SECRET_PATTERNS,
    ("databricks_oauth_secret", DATABRICKS_OAUTH_SECRET),
    ("signed_token", SIGNED_TOKEN),
    ("url_password", re.compile(
        r"[A-Za-z0-9]://[^\s:/@]{0,100}:(?P<value>[^\s/@]{6,200})@"
    )),
    # Shape says nothing about a password, so only what is called one, and has a letter and a digit
    ("labelled_password", re.compile(
        r"(?i:passw(?:or)?d|passphrase|client[ _-]?secret|secret[ _-]?(?:access[ _-]?)?key"
        r"|api[ _-]?key|(?<![a-z])pwd)[\"'`]?\s{0,5}[:=]{1,2}[*_]{0,2}\s{0,5}[\"'`]?"
        r"(?P<value>[^\s\"'`,;]{8,200})"
    )),
    # Labels that are also ordinary words (#510): what follows may not look like words either
    ("labelled_token", re.compile(
        rf"(?i:(?:{_NOT_FOR_A_REQUEST}token|secret|account[ _-]?key|shared[ _-]?access[ _-]?key)"
        r"[\"'`]?\s{0,5}[:=]{1,2}[*_]{0,2}\s{0,5}[\"'`]?|bearer\s{1,5})"
        r"(?P<value>[A-Za-z0-9+/=_.~-]{8,200})"
    )),
)
# One part of a name: "OAuth2", "prod1", "k8s", "2026". A random text has digits in more places
_WORDISH = re.compile(
    r"(?:(?:[a-z]+)?(?:[A-Z]{1,3}[a-z]{2,})*|[A-Z]+)[0-9]{0,4}(?:[a-z]*|[A-Z]*)"
)
_NOT_A_VALUE = re.compile(
    r"[$<{\[(%*/]"  # a variable, or <your-password>
    r"|[A-Za-z_]\w*(?:\.\w+)+$"  # config.db.password
    r"|[A-Z][A-Z0-9]*(?:[-_/][A-Z0-9]+)+$"  # DB_PASSWORD_1, AES-256-GCM
    r"|\d+-[a-z]+$"  # 32-character
)
_PLACEHOLDER = re.compile(r"(?i)your|example|x{4}|placeholder|redacted|changeme|\.\.|\u2026")
# The kinds that can run on into another word, and what each starts with
_START_OF = {
    "github_token": re.compile(r"^gh[pousr]_"),
    "github_fine_grained": re.compile(r"^github_pat_"),
    "openai_or_anthropic_key": re.compile(r"^sk-(?:[A-Za-z]+[0-9]*-){0,2}"),
}
_COUNTED = re.compile(r"(?i)12345|abcde")  # as in a sample
_HASH = re.compile(r"[0-9a-f]{40}")
_NO_KEY_FOLLOWS = re.compile(r"""(?:\s|\\[nr]|["'+>|]){0,40}(?:[.\u2026<\[{$*`]|(?i:your|x{4}))""")


# Python runs nothing else during one search, so a long text is searched a piece at a time. Each
# piece reads on into the next, by more than the longest token.
_SEARCH_CHARS, _SEARCH_OVERLAP = 500_000, 20_000


def secret_in(text: str) -> str | None:
    """The name in ``SECRET_SHAPES`` of the first secret found in ``text``, never the secret.

    It stops a token that was left in by accident. It does not know a password without a label or
    without a digit, a token of any other service, or one that is split, encoded or hidden.
    """
    for start in range(0, len(text), _SEARCH_CHARS):
        end = start + _SEARCH_CHARS + _SEARCH_OVERLAP
        for name, pattern in SECRET_SHAPES:
            for match in pattern.finditer(text, start, end):
                if not _is_placeholder(name, match):
                    return name
    return None


def _merged(spans: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    """In order, and one for all that overlap or touch."""
    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = merged[-1][0], max(end, merged[-1][1])
        else:
            merged.append((start, end))
    return merged


def kinds_in(text: str) -> list[str]:
    """Every kind of secret in ``text``, such as a reader's. One secret is one kind: the first of
    ``SECRET_SHAPES`` that it fits."""
    taken: list[tuple[int, int]] = []
    kinds: list[str] = []
    for name, pattern in SECRET_SHAPES:
        new, at = [], 0
        for match in pattern.finditer(text):
            start, end = match.span()
            while at < len(taken) and taken[at][1] <= start:
                at += 1
            if _is_placeholder(name, match) or (at < len(taken) and taken[at][0] < end):
                continue
            new.append((start, end))
        if new:
            taken = _merged([*taken, *new])
            kinds.append(name)
    return kinds


TAKEN_OUT = "[a password or token was removed]"
# With "." too: the parts of the signed tokens that follow, or of an encrypted one, which has five
_REST_OF_TOKEN = re.compile(
    r"[A-Za-z0-9_+/=-]*"
    r"(?:\.(?=[A-Za-z0-9_+/=-]*?eyJ)[A-Za-z0-9_+/=-]+(?:\.[A-Za-z0-9_+/=-]+){0,2})*"
    r"(?:\.[A-Za-z0-9_+/=-]{1,16384}){0,4}"
)
_REST_OF_PASSWORD = re.compile(r"[^\s\"'`,;@]*")
_TO_THE_QUOTE = {q: re.compile(rf"(?:\\.|[^{q}\\])*", re.DOTALL) for q in "\"'`"}
_END_OF_KEY = re.compile(r"-----END [A-Z0-9 ]{0,40}-----")


def without_secrets(text: str | None) -> str | None:
    """``text`` with fixed words for all that ``secret_in`` would find in it.

    For a reader's words, wherever they go: the package, the page, the chat agent and a later
    question to a model. The partner cannot edit them, and the reader may have copied a token from
    the screen. In a package the file is refused then, not the words (``package.refuse_seen``), and
    the words are sent like this if the partner says that it is not a real one. What was typed is
    refused as it is.
    """
    if text is None:
        return None
    # All are looked for in the text as it came: one that is replaced first can hide the start of
    # the next, whose rest then stays
    found: list[tuple[int, int]] = []
    for name, pattern in SECRET_SHAPES:
        found = _merged([*found, *_spans(text, name, pattern, found)])
    kept, at = [], 0
    for start, end in found:
        kept += text[at:start], TAKEN_OUT
        at = end
    left = "".join(kept) + text[at:]
    return TAKEN_OUT if secret_in(left) else left


def _spans(
    text: str, name: str, pattern: re.Pattern[str], found: list[tuple[int, int]]
) -> Iterator[tuple[int, int]]:
    """Where each secret of one shape starts, and where all that belongs to it ends. A value with
    a secret in it that was ``found`` already is no placeholder, whatever else it looks like."""
    labelled = "value" in pattern.groupindex
    look_from = done = 0
    while match := pattern.search(text, look_from):
        start, end = match.span("value" if labelled else 0)
        # A value can hold the label of the next one: "password: password: ..."
        look_from = start if labelled else end
        if _is_placeholder(name, match):
            last = bisect.bisect_left(found, (end, 0)) - 1  # the last that starts before its end
            if not labelled or last < 0 or found[last][1] <= start:
                continue
        if name == "signed_token":  # the pattern takes in what is glued before it
            start = text.index("eyJ", start)
        if end <= done:  # in the one before, which was followed to its end
            end = done
        elif name == "private_key_pem":  # the pattern is only its first line
            foot = _END_OF_KEY.search(text, end)
            end = foot.end() if foot else len(text)
        elif labelled and text[start - 1] in _TO_THE_QUOTE:  # it can have spaces
            rest = _TO_THE_QUOTE[text[start - 1]].match(text, start)
            end = max(end, rest.end()) if rest else end
        else:  # a pattern can stop before the token does
            rest = (_REST_OF_PASSWORD if labelled else _REST_OF_TOKEN).match(text, end)
            end = rest.end() if rest else end
        done = end
        yield start, end


def is_text(name: str) -> bool:
    """Whether ``check_file`` reads a file with this name as text."""
    return os.path.splitext(name)[1].lower() in (".md", ".txt")


def _looks_random(start: str) -> bool:
    """Whether what is before the "example" or "xxxx" is already a whole token, and not of words."""
    if len(start) < 20 or _COUNTED.search(start):
        return False
    return _HASH.match(start) is not None or (
        all(any(map(is_one, start)) for is_one in (str.isdigit, str.isupper, str.islower))
        and not all(_WORDISH.fullmatch(part) for part in re.split(r"[-_]", start))
    )


def _is_placeholder(name: str, match: re.Match[str]) -> bool:
    if name == "private_key_pem":  # the pattern is only its first line
        return _NO_KEY_FOLLOWS.match(match.string, match.end()) is not None
    value = match.groupdict().get("value")
    found = value or match.group()
    if name == "signed_token":  # so long that any four letters turn up in a real one
        return len(set(found.rpartition(".")[2].lower())) <= 2
    repeated = len(set(found[-16:].lower())) <= 2  # XXXX, 0000
    has_digit = any(c.isdigit() for c in found)
    if value is not None and not has_digit:  # first, as it is quick
        return True
    word = _PLACEHOLDER.search(found)
    if repeated or word:
        start = found[:min(word.start() if word else len(found), len(found) - 16 * repeated)]
        if name not in _START_OF or not _looks_random(_START_OF[name].sub("", start)):
            return True
    if name == "labelled_token" and (
        match.string[match.end():match.end() + 1] in tuple("([{<$")  # code, or a longer form
        or all(_WORDISH.fullmatch(part) for part in re.split(r"[-_./+=~]", found))
    ):
        return True
    if value is None:  # an AWS key can be all letters; the others are too long to have no digit
        return not has_digit and name != "aws_access_key"
    return (
        not any(c.isalpha() for c in value)
        or "(" in value
        or "://" in value
        or _NOT_A_VALUE.match(value) is not None
    )


# --- pictures --------------------------------------------------------------------------------


class _Limit:
    """What one file may still use up; past that it is refused with ``code``."""

    def __init__(self, left: int, code: str) -> None:
        self.left, self.code = left, code

    def take(self, used: int = 1) -> None:
        self.left -= used
        if self.left < 0:
            raise FileRefused(self.code)


def _parts() -> _Limit:
    return _Limit(MAX_PARTS, "broken_file")


def _png(content: bytes) -> CheckedFile:
    if not content.startswith(b"\x89PNG\r\n\x1a\n"):
        raise FileRefused("wrong_content")
    view, parts, seen = memoryview(content), _parts(), set()
    pos = 8
    while b"IEND" not in seen:
        parts.take()
        if len(content) - pos < 12:
            raise FileRefused("broken_file")
        length = int.from_bytes(content[pos : pos + 4], "big")
        kind = content[pos + 4 : pos + 8]
        end = pos + 8 + length
        if (
            end + 4 > len(content)
            or zlib.crc32(view[pos + 4 : end]) != int.from_bytes(content[end : end + 4], "big")
            or (not seen and kind != b"IHDR")
            or (kind == b"IEND" and length)
        ):
            raise FileRefused("broken_file")
        seen.add(kind)
        pos = end + 4
    if b"IDAT" not in seen:
        raise FileRefused("broken_file")
    if pos != len(content):
        raise FileRefused("trailing_data")
    return CheckedFile("image/png")


# In picture data 0xFF is followed by 0 (a plain 0xFF), a restart marker, or fill bytes
_JPEG_MARKER = re.compile(rb"\xff[^\x00\xd0-\xd7\xff]")
_JPEG_FRAMES = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}


def _jpeg(content: bytes) -> CheckedFile:
    if not content.startswith(b"\xff\xd8\xff"):
        raise FileRefused("wrong_content")
    parts = _parts()
    pos, frame, scan = 2, False, False
    while True:
        parts.take()
        # Between segments the marker comes at once; after a scan it is wherever the data ends
        match = _JPEG_MARKER.search(content, pos)
        if match is None or (not scan and content[pos : match.start()].strip(b"\xff")):
            raise FileRefused("broken_file")
        marker, pos = content[match.end() - 1], match.end()
        if marker == 0xD9:
            break
        length = int.from_bytes(content[pos : pos + 2], "big")
        if length < 2 or pos + length > len(content):
            raise FileRefused("broken_file")
        pos += length
        frame = frame or marker in _JPEG_FRAMES
        scan = scan or marker == 0xDA
    if not frame or not scan:
        raise FileRefused("broken_file")
    if pos != len(content):
        raise FileRefused("trailing_data")
    return CheckedFile("image/jpeg")


# --- pdf -------------------------------------------------------------------------------------


def _pdf_name(name: str) -> bytes:
    """A pattern for a pdf name; any of its letters may be written as ``#`` and two hex digits."""
    return b"/" + b"".join(b"(?:%c|(?i:#%02x))" % (letter, letter) for letter in name.encode())


# /EF alone is short enough to turn up in compressed data, so what follows it must fit too
_PDF_FILE_KEY = _pdf_name("EF") + rb"[\s\0]{0,32}(?:<<|\d{1,10}[\s\0]{1,32}\d{1,10}[\s\0]{1,32}R)"
_PDF_ATTACHMENT = re.compile(
    b"|".join((_pdf_name("EmbeddedFile"), _pdf_name("FileAttachment"), _PDF_FILE_KEY))
)
_PDF_FOLLOWS = bytes.maketrans(b"\0\t\n\v\f\r<0123456789", b" " * 17)  # what may follow /EF
_PDF_ENCRYPT = re.compile(_pdf_name("Encrypt") + rb"[\s\0]{0,32}(?:<<|\d)")
_PDF_OVERLAP = 200  # more than the longest match, for one that crosses two pieces
_PDF_OBJECT = re.compile(rb"(?<!end)obj[\s\0]*+(?=<<|%)")
_PDF_STREAM = re.compile(rb"(?<!end)stream[\s\0]*+")  # no deflated data begins with a space
_PDF_DATA = re.compile(rb"[\s\0]*+(?:stream[\s\0]*+|(%))")  # a comment may hide the keyword
_PDF_DELIMITER = re.compile(rb"[%(<>]")
_PDF_STRING = re.compile(rb"[()]|\\.", re.DOTALL)
_PDF_LINE_END = re.compile(rb"[\r\n]|\Z")
_PDF_WORD = re.compile(rb"/?[^\s\0/<>\[\](){}%]+|/|[\[\]]|<<|>>")
_PDF_ESCAPE = re.compile(rb"#([0-9A-Fa-f]{2})")
_PDF_PACKED_START = re.compile(rb"\s*\d+\s+\d+\s")


def _pdf(content: bytes) -> CheckedFile:
    if not content.startswith(b"%PDF-"):
        raise FileRefused("wrong_content")
    end = content.rfind(b"%%EOF")
    if end < 0:
        raise FileRefused("broken_file")
    if content[end + 5 :].strip(b"\0\t\n\f\r "):
        raise FileRefused("trailing_data")
    if _PDF_ENCRYPT.search(content):
        raise FileRefused("pdf_locked")
    if _PDF_ATTACHMENT.search(content):
        raise FileRefused("attachment")
    packed = _object_streams(content)
    left = _Limit(MAX_UNPACKED_BYTES, "pdf_too_detailed")
    search = _Limit(MAX_PDF_SEARCH, "pdf_too_detailed")
    streams = _Limit(MAX_PARTS, "pdf_unreadable")
    # Streams can lie inside each other, so what goes in is limited as well as what comes out
    reads = _Limit(MAX_PDF_READS * len(content) + (1 << 20), "pdf_unreadable")
    # Every stream, found by its keyword wherever that is, so nothing rests on how it is labelled
    for start in sorted(packed | {match.end() for match in _PDF_STREAM.finditer(content)}):
        if _is_deflated(content, start):
            streams.take()
            _scan_stream(content, start, left, search, reads, packed=start in packed)
        elif start in packed:
            raise FileRefused("pdf_unreadable")
    return CheckedFile("application/pdf")


def _refuse_attachment(data: bytes, search: _Limit, *, packed: bool) -> None:
    """Refuse unpacked ``data`` if it names an attachment.

    An object stream (``packed``) is text, so the whole pattern runs over it. Everything else is
    nearly always a picture, where one flat colour can spell the start of a name in every pixel.
    There only the plain names are looked for: no tool writes their letters as codes.

    ``search`` is charged for what costs more than one look at each byte.
    """
    if packed:
        search.take(64 * data.count(b"/") + 1000 * (data.count(b"#") + data.count(b"/EF")))
        if _PDF_ATTACHMENT.search(data):
            raise FileRefused("attachment")
        return
    if b"/EmbeddedFile" in data or b"/FileAttachment" in data:
        raise FileRefused("attachment")
    if b"/EF" not in data:
        return
    search.take(len(data))
    follows = data.translate(_PDF_FOLLOWS)
    at = follows.find(b"/EF ")
    while at >= 0:
        search.take(1000)  # up to 2 microseconds
        if _PDF_ATTACHMENT.match(data, at):
            raise FileRefused("attachment")
        at = follows.find(b"/EF ", at + 4)


def _is_deflated(content: bytes, start: int) -> bool:
    header = content[start : start + 2]
    return len(header) == 2 and header[0] & 15 == 8 and int.from_bytes(header, "big") % 31 == 0


def _scan_stream(
    content: bytes, start: int, left: _Limit, search: _Limit, reads: _Limit, *, packed: bool
) -> None:
    """Look for an attachment in what the stream unpacks to, a piece at a time.

    Other data can look deflated, so only an object stream (``packed``) must unpack to its end.
    """
    inflater, view = zlib.decompressobj(), memoryview(content)
    tail, first, size = b"", True, 4096
    while not inflater.eof:
        data = inflater.unconsumed_tail
        if not data:
            data, start, size = view[start : start + size], start + size, min(2 * size, 65536)
        if not len(data):
            break
        try:
            piece = inflater.decompress(data, 1 << 20)
        except zlib.error:
            reads.take(len(data))
            break
        reads.take(len(data) - len(inflater.unconsumed_tail) - len(inflater.unused_data))
        if packed and first and piece and not _PDF_PACKED_START.match(piece):
            raise FileRefused("pdf_unreadable")
        first = first and not piece
        left.take(len(piece))
        joined = tail + piece
        _refuse_attachment(joined, search, packed=packed)
        tail = joined[-_PDF_OVERLAP:]
    if packed and not inflater.eof:
        raise FileRefused("pdf_unreadable")


def _object_streams(content: bytes) -> set[int]:
    """Where the data of each object stream starts. A pdf can list its attachments in one.

    One with any filter but plain deflate is refused, because what is in it would go unseen. One
    with no filter is left out: it was searched with the rest of the file.
    """
    found = set()
    work = _Limit(MAX_PDF_WORK, "pdf_unreadable")
    for match in _PDF_OBJECT.finditer(content):
        work.take(200)
        text, end = _dictionary(content, match.end(), work)
        data = _PDF_DATA.match(content, end)
        if not any(mark in text for mark in (b"/First", b"/ObjStm", b"#")):
            continue  # neither name is there, also not in another spelling
        work.take(50 * text.count(b"#"))
        words = [
            _PDF_ESCAPE.sub(lambda code: bytes((int(code[1], 16),)), word)
            if b"#" in word else word
            for word in _PDF_WORD.findall(text)
        ]
        work.take(30 * len(words))
        # /N and /First are what a reader needs; /Type is only a label
        labelled = b"/ObjStm" in words or (
            _has_number(words, b"/N") and _has_number(words, b"/First")
            if data is None else b"/N" in words and b"/First" in words
        )
        if not labelled:
            continue
        if data is None or data[1] or b"/DecodeParms" in words:
            raise FileRefused("pdf_unreadable")
        if b"/Filter" not in words:
            continue
        at = words.index(b"/Filter") + 1
        if words.count(b"/Filter") > 1 or (
            words[at] != b"/FlateDecode" and words[at : at + 3] != [b"[", b"/FlateDecode", b"]"]
        ):
            raise FileRefused("pdf_unreadable")
        found.add(data.end())
    return found


def _has_number(words: list[bytes], name: bytes) -> bool:
    """A plain number, as in an object stream; an outline has references (``5 0 R``) or names."""
    at = words.index(name) + 1 if name in words else len(words)
    return words[at : at + 1] != [] and words[at].isdigit() and words[at + 2 : at + 3] != [b"R"]


def _dictionary(content: bytes, pos: int, work: _Limit) -> tuple[bytes, int]:
    """The dictionary at ``pos`` without its strings and comments, and where it ends.

    ``(b"", pos)`` when there is none. One that never closes is refused.
    """
    pieces: list[bytes] = []
    depth = 0
    while True:
        delimiter = _PDF_DELIMITER.search(content, pos)
        if delimiter is None:
            raise FileRefused("pdf_unreadable")
        at = delimiter.start()
        work.take(at - pos + 100)
        if not depth and content[pos:at].strip(b"\0\t\n\f\r "):
            return b"", pos
        pieces.append(content[pos:at])
        pair = content[at : at + 2]
        if pair in (b"<<", b">>"):
            depth += 1 if pair == b"<<" else -1
            pieces.append(pair)
            pos = at + 2
            if depth <= 0:
                text = b"".join(pieces)
                if len(text) > MAX_PDF_DICTIONARY_BYTES:
                    raise FileRefused("pdf_unreadable")
                return text, pos
        elif pair[:1] == b"%":
            line_end = _PDF_LINE_END.search(content, at)
            pos = line_end.end() if line_end else len(content)
            work.take(2 * (pos - at))
            pieces.append(b" ")
        elif not depth:
            return b"", pos
        elif pair[:1] == b"(":
            pos = _string_end(content, at, work)
            pieces.append(b" ")
        else:  # a hex string; a single ">" cannot open one
            pos = content.find(b">", at) + 1
            if pos <= at + 1:
                raise FileRefused("pdf_unreadable")
            work.take(pos - at)
            pieces.append(b" ")


def _string_end(content: bytes, pos: int, work: _Limit) -> int:
    depth = 0
    while mark := _PDF_STRING.search(content, pos):
        work.take(mark.end() - pos + 100)
        pos = mark.end()
        depth += {b"(": 1, b")": -1}.get(mark[0], 0)
        if not depth:
            return pos
    raise FileRefused("pdf_unreadable")


# --- clips -----------------------------------------------------------------------------------


def _clip(media_type: str, duration_s: float, tracks: set[object], video: object, sound: object
          ) -> CheckedFile:
    if not 0 < duration_s <= MAX_DURATION_S:  # also false for NaN
        raise FileRefused("no_duration")
    if video not in tracks:
        raise FileRefused("no_video")
    return CheckedFile(media_type, duration_s, sound in tracks)


_MP4_FIRST = (b"ftyp", b"moov", b"mdat", b"free", b"skip", b"wide", b"pnot")


def _mp4(content: bytes) -> CheckedFile:
    if content[4:8] not in _MP4_FIRST:
        raise FileRefused("wrong_content")
    parts = _parts()
    movies = []
    # To the end, although the movie may come first: the boxes must add up to the file
    for kind, start, end in _boxes(content, 0, len(content), parts):
        if kind == b"moov":
            movies.append((start, end))
    if len(movies) > 1:
        raise FileRefused("broken_file")
    duration_s, tracks = 0.0, set()
    for kind, start, end in _boxes(content, *movies[0], parts) if movies else ():
        if kind == b"mvhd":
            duration_s = duration_s or _mvhd_seconds(content[start : min(end, start + 32)])
        elif kind == b"trak":
            for inner, media_start, media_end in _boxes(content, start, end, parts):
                if inner == b"mdia":
                    for leaf, at, stop in _boxes(content, media_start, media_end, parts):
                        if leaf == b"hdlr" and stop - at >= 12:
                            tracks.add(content[at + 8 : at + 12])
    quicktime = content[4:8] != b"ftyp" or content[8:12] == b"qt  "
    media_type = "video/quicktime" if quicktime else "video/mp4"
    return _clip(media_type, duration_s, tracks, b"vide", b"soun")


def _boxes(content: bytes, pos: int, end: int, parts: _Limit) -> Iterator[tuple[bytes, int, int]]:
    """``(type, start, end)`` of the content of each box. They must fill ``pos`` to ``end``.

    A size of 0 ("up to the end of the file") is refused: anything added to the file would then
    count as part of that box.
    """
    while pos < end:
        parts.take()
        size, start = int.from_bytes(content[pos : pos + 4], "big"), pos + 8
        if size == 1:
            size, start = int.from_bytes(content[pos + 8 : pos + 16], "big"), pos + 16
        if start > end or not start - pos <= size <= end - pos:
            raise FileRefused("broken_file")
        yield content[pos + 4 : pos + 8], start, pos + size
        pos += size


def _mvhd_seconds(header: bytes) -> float:
    """0 when the length is missing, or all ones, which means "unknown"."""
    layout = struct.Struct(">20xIQ" if header[:1] == b"\x01" else ">12xII")
    if len(header) < layout.size:
        return 0.0
    scale, duration = layout.unpack_from(header)
    unknown = (1 << (64 if header[0] == 1 else 32)) - 1
    return duration / scale if scale and duration != unknown else 0.0


_EBML, _DOC_TYPE = b"\x1a\x45\xdf\xa3", b"\x42\x82"
_SEGMENT, _CLUSTER = b"\x18\x53\x80\x67", b"\x1f\x43\xb6\x75"
_INFO, _SCALE, _DURATION = b"\x15\x49\xa9\x66", b"\x2a\xd7\xb1", b"\x44\x89"
_TRACKS, _TRACK, _TRACK_TYPE = b"\x16\x54\xae\x6b", b"\xae", b"\x83"
_ATTACHMENTS = b"\x19\x41\xa4\x69"


def _webm(content: bytes) -> CheckedFile:
    if not content.startswith(_EBML):
        raise FileRefused("wrong_content")
    parts = _parts()
    header_end = 0
    for _, start, header_end, _ in _elements(content, 0, len(content), parts):
        fields = dict(_fields(content, start, header_end, parts))
        if fields.get(_DOC_TYPE, b"").rstrip(b"\0") != b"webm":
            raise FileRefused("wrong_content")
        break
    segment = next(_elements(content, header_end, len(content), parts), None)
    if segment is None or segment[0] != _SEGMENT:
        raise FileRefused("broken_file")
    _, start, end, _ = segment
    if end != len(content):
        raise FileRefused("trailing_data")
    duration_s, tracks = 0.0, set()
    for name, at, stop, known in _elements(content, start, end, parts):
        if not known and name != _CLUSTER:
            raise FileRefused("broken_file")
        if not known and not duration_s:  # a live recording, whose blocks can be past counting
            raise FileRefused("no_duration")
        if name == _ATTACHMENTS:
            raise FileRefused("attachment")
        if name == _INFO:
            duration_s = duration_s or _info_seconds(dict(_fields(content, at, stop, parts)))
        elif name == _TRACKS:
            for inner, track_at, track_stop, _ in _elements(content, at, stop, parts):
                if inner == _TRACK:
                    fields = dict(_fields(content, track_at, track_stop, parts))
                    tracks.add(int.from_bytes(fields.get(_TRACK_TYPE, b""), "big"))
    return _clip("video/webm", duration_s, tracks, 1, 2)


def _elements(
    content: bytes, pos: int, end: int, parts: _Limit
) -> Iterator[tuple[bytes, int, int, bool]]:
    """``(id, start, end, size is known)`` of each element. They must fill ``pos`` to ``end``.

    A live recording leaves sizes unknown. What is inside such an element comes next, in the same
    row, because only the next element of its own level says where it ended.
    """
    while pos < end:
        parts.take()
        name_end = pos + _vint_length(content, pos, end, 4)
        start = name_end + _vint_length(content, name_end, end, 8)
        bits = 7 * (start - name_end)
        size = int.from_bytes(content[name_end:start], "big") & ((1 << bits) - 1)
        known = size != (1 << bits) - 1
        stop = start + size if known else end
        if stop > end:
            raise FileRefused("broken_file")
        yield content[pos:name_end], start, stop, known
        pos = stop if known else start


def _vint_length(content: bytes, pos: int, end: int, longest: int) -> int:
    """The leading zero bits of a variable-length number say how many bytes it has."""
    length = 9 - content[pos].bit_length() if pos < end else 9
    if length > longest or pos + length > end:
        raise FileRefused("broken_file")
    return length


def _fields(content: bytes, pos: int, end: int, parts: _Limit) -> Iterator[tuple[bytes, bytes]]:
    """The short values in an element; a number or a type name is at most 8 bytes."""
    for name, start, stop, _ in _elements(content, pos, end, parts):
        if stop - start <= 8:
            yield name, content[start:stop]


def _info_seconds(fields: dict[bytes, bytes]) -> float:
    raw = fields.get(_DURATION, b"")
    if len(raw) not in (4, 8):
        return 0.0
    (ticks,) = struct.unpack(">f" if len(raw) == 4 else ">d", raw)
    scale = int.from_bytes(fields.get(_SCALE, b""), "big") or 1_000_000  # nanoseconds a tick
    return ticks * scale / 1e9 if math.isfinite(ticks) else 0.0


# --- repo bundles ----------------------------------------------------------------------------


def _repo_bundle(content: bytes) -> CheckedFile:
    """A bundle of the whole repo that git accepts, checked in a private folder that is removed.

    ``git bundle verify`` reads only the header, so the pack's own checksum is compared too. The
    objects are not opened here: the reviewer does that in its own process.
    """
    start = re.match(rb"# v[23] git bundle\n", content)
    if start is None:
        raise FileRefused("not_a_bundle")
    header_end = content.find(b"\n\n", start.end() - 1, MAX_BUNDLE_HEADER_BYTES)
    if header_end < 0:
        raise FileRefused("broken_bundle")
    lines = content[start.end() : header_end].split(b"\n")
    # "-" names a commit the reader must already have; a filter means files were left out
    if any(line.startswith((b"-", b"@filter")) for line in lines):
        raise FileRefused("bundle_incomplete")
    pack = memoryview(content)[header_end + 2 :]
    if (
        all(line.startswith(b"@") or not line for line in lines)
        or bytes(pack[:4]) != b"PACK"
        or hashlib.sha1(pack[:-20], usedforsecurity=False).digest() != pack[-20:]
    ):
        raise FileRefused("broken_bundle")
    if not any(line.endswith(b" HEAD") for line in lines):
        raise FileRefused("bundle_no_head")
    try:
        with tempfile.TemporaryDirectory(prefix="codaf_bundle_") as folder:
            home, bare = Path(folder, "home"), Path(folder, "repo.git")
            home.mkdir(mode=0o700)
            bundle = Path(folder, "upload.bundle")
            bundle.write_bytes(content)
            _git(home, home, "init", "--bare", "--quiet", str(bare), timeout=GIT_TIMEOUT_SECONDS)
            try:
                _git(bare, home, "bundle", "verify", "--quiet", str(bundle),
                     timeout=GIT_TIMEOUT_SECONDS)
            except EvidenceTreeError:
                raise FileRefused("broken_bundle") from None
    except (subprocess.TimeoutExpired, OSError, EvidenceTreeError):
        raise TemporaryFailure("git_unavailable") from None
    return CheckedFile("application/x-git-bundle")


_PARSERS: dict[str, Callable[[bytes], CheckedFile]] = {
    ".mp4": _mp4,
    ".mov": _mp4,
    ".webm": _webm,
    ".png": _png,
    ".jpg": _jpeg,
    ".jpeg": _jpeg,
    ".pdf": _pdf,
    ".md": _text("text/markdown"),
    ".txt": _text("text/plain"),
}
_EXTENSIONS = {
    "demo": set(CLIP_ENDINGS),
    "diagram": {".png", ".jpg", ".jpeg", ".pdf"},
    "other": set(_PARSERS),
}
