"""Opens an uploaded file and decides whether it is what it says it is (#375).

``check_file`` runs on every upload before a reader sees it and before it can be packaged. It
returns the type and length found in the content, or raises ``FileRefused``. Code and archives are
refused outside ``repo_bundle``, because only videos, pictures and documents may leave the owner's
workspace. Code pasted into prose, or shown in a picture, cannot be found here: the owner sees and
approves the exact files before they are sent.

Files are hostile input. Every parser below only moves forward through the bytes, never calls
itself, and stops after ``MAX_PARTS`` parts. It still takes up to seconds on a large file, so call
it in a thread (``asyncio.to_thread``).
"""

from __future__ import annotations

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
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from codaf.evidence.tree import EvidenceTreeError, _git
from codaf.validation.gateway import TemporaryFailure

# The most bytes an upload of each kind may have.
MAX_BYTES = {
    "demo": 24_000_000,
    "diagram": 20_000_000,
    "other": 24_000_000,
    "repo_bundle": 100_000_000,
}
MAX_PARTS = 100_000  # boxes, chunks, segments or elements in one file
MAX_UNPACKED_BYTES = 64 * 1024 * 1024  # from all the compressed objects of one pdf
MAX_BUNDLE_HEADER_BYTES = 4 * 1024 * 1024
MAX_DURATION_S = 24 * 60 * 60
GIT_TIMEOUT_SECONDS = 60.0

# What is wrong, then what the partner can do about it.
REFUSALS = {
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
    "no_duration": "The video does not say how long it is. Export it again as mp4.",
    "no_video": "The file has no picture, only sound. Upload a screen recording.",
    "not_a_bundle": (
        "This is not a git bundle. Make one with: git bundle create repo.bundle HEAD --all."
    ),
    "bundle_incomplete": (
        "The bundle does not hold the whole repository. From a full clone, run: "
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

_GIT_BUNDLE = re.compile(rb"# v\d+ git bundle\r?\n")
_ARCHIVE_STARTS = (
    b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08",  # zip
    b"\x1f\x8b", b"\x1f\x9d", b"\x1f\xa0",  # gzip, compress
    b"BZh", b"\xfd7zXZ\x00", b"7z\xbc\xaf\x27\x1c", b"Rar!\x1a\x07", b"\x28\xb5\x2f\xfd",
    b"\x04\x22\x4d\x18", b"LZIP", b"MSCF", b"xar!", b"!<arch>\n",
    b"070701", b"070702", b"070707", b"\xc7\x71", b"\x71\xc7",  # cpio
)
# A zip's last record, for one that is not split. ``is_zipfile`` looks only near the end.
_ZIP_END = b"PK\x05\x06\0\0\0\0"
_PATCH = re.compile(r"^(?:diff --git|--- [^\n]*\n\+\+\+ )", re.MULTILINE)


def _is_archive(content: bytes) -> bool:
    if (
        content.startswith(_ARCHIVE_STARTS)
        or content[257:262] == b"ustar"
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
        return CheckedFile(media_type)

    return parse


# --- pictures --------------------------------------------------------------------------------


class _Parts:
    """Counts the parts of one file, so that millions of tiny ones are refused."""

    def __init__(self) -> None:
        self.left = MAX_PARTS

    def take(self) -> None:
        self.left -= 1
        if self.left < 0:
            raise FileRefused("broken_file")


def _png(content: bytes) -> CheckedFile:
    if not content.startswith(b"\x89PNG\r\n\x1a\n"):
        raise FileRefused("wrong_content")
    view, parts, seen = memoryview(content), _Parts(), set()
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
    parts = _Parts()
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
_PDF_ATTACHMENT = re.compile(
    _pdf_name("EmbeddedFile")
    + b"|" + _pdf_name("FileAttachment")
    + b"|" + _pdf_name("EF") + rb"[\s\0]{0,32}(?:<<|\d{1,10}[\s\0]{1,32}\d{1,10}[\s\0]{1,32}R)"
)
_PDF_ENCRYPT = re.compile(_pdf_name("Encrypt") + rb"[\s\0]{0,32}(?:<<|\d)")
_PDF_PACKED = re.compile(_pdf_name("ObjStm"))
_PDF_STREAM = re.compile(rb"stream\r?\n")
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
    for objects in _packed_objects(content):
        if _PDF_ATTACHMENT.search(objects):
            raise FileRefused("attachment")
    return CheckedFile("application/pdf")


def _packed_objects(content: bytes) -> Iterator[bytes]:
    """Unpack each object stream: a pdf can keep the list of its attachments in one.

    One that is not simply deflated is refused, because what is in it would go unseen.
    """
    left, pos = MAX_UNPACKED_BYTES, 0
    while packed := _PDF_PACKED.search(content, pos):
        start = _PDF_STREAM.search(content, packed.end())
        pos = content.find(b"endstream", start.end()) if start else -1
        if start is None or pos < 0:
            raise FileRefused("pdf_unreadable")
        inflater = zlib.decompressobj()
        try:
            objects = inflater.decompress(content[start.end() : pos], left + 1)
        except zlib.error:
            raise FileRefused("pdf_unreadable") from None
        left -= len(objects)
        if left < 0 or not inflater.eof or (objects and not _PDF_PACKED_START.match(objects)):
            raise FileRefused("pdf_unreadable")
        yield objects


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
    parts = _Parts()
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


def _boxes(content: bytes, pos: int, end: int, parts: _Parts) -> Iterator[tuple[bytes, int, int]]:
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
    parts = _Parts()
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
    content: bytes, pos: int, end: int, parts: _Parts
) -> Iterator[tuple[bytes, int, int, bool]]:
    """``(id, start, end, size is known)`` of each element. They must fill ``pos`` to ``end``.

    A live recording leaves sizes unknown. Such an element is taken to run to ``end``.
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
        pos = stop


def _vint_length(content: bytes, pos: int, end: int, longest: int) -> int:
    """The leading zero bits of a variable-length number say how many bytes it has."""
    length = 9 - content[pos].bit_length() if pos < end else 9
    if length > longest or pos + length > end:
        raise FileRefused("broken_file")
    return length


def _fields(content: bytes, pos: int, end: int, parts: _Parts) -> Iterator[tuple[bytes, bytes]]:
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
    "demo": {".mp4", ".mov", ".webm"},
    "diagram": {".png", ".jpg", ".jpeg", ".pdf"},
    "other": set(_PARSERS),
}
