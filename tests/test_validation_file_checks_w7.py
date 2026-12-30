"""What an uploaded file must be before anything reads or packages it (#375)."""

from __future__ import annotations

import hashlib
import io
import re
import struct
import subprocess
import tarfile
import time
import zipfile
import zlib
from collections.abc import Callable
from pathlib import Path

import pytest

from codaf.security.secret_patterns import SECRET_PATTERNS
from codaf.validation import file_checks
from codaf.validation.file_checks import MAX_BYTES, REFUSALS, CheckedFile, FileRefused
from codaf.validation.gateway import TemporaryFailure


def check(kind: str, name: str, content: bytes) -> CheckedFile:
    sha256 = hashlib.sha256(content).hexdigest()
    return file_checks.check_file(kind, name, content, size=len(content), sha256=sha256)


def refusal(kind: str, name: str, content: bytes) -> str:
    with pytest.raises(FileRefused) as refused:
        check(kind, name, content)
    assert refused.value.code in REFUSALS
    return refused.value.code


# --- small files, built here -----------------------------------------------------------------


def chunk(kind: bytes, data: bytes = b"") -> bytes:
    crc = struct.pack(">I", zlib.crc32(kind + data))
    return struct.pack(">I", len(data)) + kind + data + crc


PIXEL = zlib.compress(b"\0\xff\0\0")


def png(*extra: bytes) -> bytes:
    header = chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    pixels = chunk(b"IDAT", PIXEL)
    return b"\x89PNG\r\n\x1a\n" + header + b"".join(extra) + pixels + chunk(b"IEND")


def segment(marker: int, data: bytes) -> bytes:
    return bytes((0xFF, marker)) + struct.pack(">H", len(data) + 2) + data


FRAME = segment(0xC0, b"\x08\0\x01\0\x01\x01\x01\x11\0")
SCAN = segment(0xDA, b"\x01\x01\0\0\x3f\0")
# A stuffed 0xFF, a restart marker and fill bytes, which are not the end of the picture
PIXELS = b"\x12\xff\x00\x34\xff\xd0\x56\xff\xff"


def jpeg(*extra: bytes) -> bytes:
    return b"\xff\xd8" + b"".join(extra) + FRAME + SCAN + PIXELS + b"\xff\xd9"


def pdf(*objects: bytes, end: bytes = b"%%EOF\r\n") -> bytes:
    body = b"\n".join((b"1 0 obj\n<< /Type /Catalog >>\nendobj", *objects))
    return b"%PDF-1.7\n" + body + b"\nstartxref\n0\n" + end


PLAIN = b"/Type/ObjStm/N 1/First 4/Filter/FlateDecode"
UNLABELLED = b"/N 1/First 4/Filter/LZWDecode"
NAMES = b"1 0 << /Names << /EmbeddedFiles 5 0 R >> >>"


def stream(entries: bytes, data: bytes, between: bytes = b"") -> bytes:
    return b"9 0 obj\n<<" + entries + b">>" + between + b"stream\n" + data + b"\nendstream\nendobj"


def object_stream(text: bytes, entries: bytes = PLAIN) -> bytes:
    return stream(entries, zlib.compress(text))


def box(kind: bytes, *parts: bytes) -> bytes:
    data = b"".join(parts)
    return struct.pack(">I", len(data) + 8) + kind + data


def track(handler: bytes) -> bytes:
    return box(b"trak", box(b"tkhd"), box(b"mdia", box(b"hdlr", bytes(8), handler, bytes(13))))


def mvhd(duration: int, scale: int = 1000) -> bytes:
    return box(b"mvhd", bytes(12), struct.pack(">II", scale, duration), bytes(80))


def mp4(
    *tracks: bytes, header: bytes | None = None, brand: bytes = b"isom", end: bytes = b""
) -> bytes:
    moov = box(b"moov", header or mvhd(5400), *(tracks or (track(b"vide"), track(b"soun"))))
    return box(b"ftyp", brand, bytes(4)) + box(b"mdat", b"frames") + moov + end


def element(name: str, *parts: bytes, size: int | None = None) -> bytes:
    """``size`` replaces the true one, which may be ``UNKNOWN_SIZE``."""
    data = b"".join(parts)
    return bytes.fromhex(name) + ((1 << 56) | (size or len(data))).to_bytes(8, "big") + data


UNKNOWN_SIZE = (1 << 56) - 1
EBML = element("1a45dfa3", element("4282", b"webm"))
VIDEO, SOUND = (element("ae", element("83", bytes((number,)))) for number in (1, 2))


def info(duration: float | None = 5400.0, *extra: bytes) -> bytes:
    length = b"" if duration is None else element("4489", struct.pack(">d", duration))
    return element("1549a966", *extra, length)


# A block, in a cluster whose end the recorder did not know yet
LIVE_CLUSTER = element("1f43b675", element("a3", b"frame"), size=UNKNOWN_SIZE)


def webm(*parts: bytes, size: int | None = None, header: bytes = EBML) -> bytes:
    parts = parts or (info(), element("1654ae6b", VIDEO, SOUND))
    return header + element("18538067", *parts, element("1f43b675", b"frames"), size=size)


def zipped() -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("client.py", "print('hello')")
    return out.getvalue()


def tarred() -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as archive:
        archive.addfile(tarfile.TarInfo("client.py"))
    return out.getvalue()


def git(cwd: Path, *args: str) -> None:
    who = ("-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false")
    subprocess.run(  # noqa: S603
        ["git", *who, "-c", "core.hooksPath=/dev/null", *args],  # noqa: S607
        cwd=cwd, check=True, capture_output=True,
    )


@pytest.fixture(scope="module")
def bundles(tmp_path_factory: pytest.TempPathFactory) -> dict[str, bytes]:
    """``whole`` holds every commit; ``part`` only the last one, so it needs the one before."""
    repo = tmp_path_factory.mktemp("repo")
    git(repo, "init", "-q", "-b", "main")
    for number in ("1", "2"):
        (repo / "client.py").write_text(f"print({number})")
        git(repo, "add", ".")
        git(repo, "commit", "-q", "-m", number)
    git(repo, "bundle", "create", "whole", "--all")
    git(repo, "bundle", "create", "part", "main~1..main")
    git(repo, "bundle", "create", "headless", "--branches")
    return {name: (repo / name).read_bytes() for name in ("whole", "part", "headless")}


def case_id(value: object) -> str | None:
    return "file" if isinstance(value, bytes) else None  # some of these are megabytes long


# --- what is accepted ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "name", "content", "expected"),
    [
        ("demo", "Demo.MP4", mp4(), CheckedFile("video/mp4", 5.4, True)),
        ("demo", "demo.mov", mp4(track(b"vide"), brand=b"qt  "),
         CheckedFile("video/quicktime", 5.4, False)),
        ("demo", "old.mov", mp4()[16:], CheckedFile("video/quicktime", 5.4, True)),  # no ftyp
        ("demo", "long.mp4",
         mp4(header=box(b"mvhd", b"\x01", bytes(19), struct.pack(">IQ", 1000, 5400), bytes(80))),
         CheckedFile("video/mp4", 5.4, True)),
        ("demo", "demo.webm", webm(), CheckedFile("video/webm", 5.4, True)),
        ("demo", "silent.webm",
         webm(info(54.0, element("2ad7b1", b"\x05\xf5\xe1\x00")), element("1654ae6b", VIDEO)),
         CheckedFile("video/webm", 5.4, False)),
        ("demo", "live.webm", webm(size=UNKNOWN_SIZE), CheckedFile("video/webm", 5.4, True)),
        ("demo", "live.webm",
         webm(info(), element("1654ae6b", VIDEO), LIVE_CLUSTER, LIVE_CLUSTER, size=UNKNOWN_SIZE),
         CheckedFile("video/webm", 5.4, False)),
        ("diagram", "a.png", png(), CheckedFile("image/png")),
        ("diagram", "a.jpeg", jpeg(segment(0xE1, b"camera \xff\xd9")), CheckedFile("image/jpeg")),
        ("diagram", "a.pdf", pdf(object_stream(b"1 0 << /Title (x) >>")),
         CheckedFile("application/pdf")),
        ("other", "clip.mp4", mp4(), CheckedFile("video/mp4", 5.4, True)),
        ("other", "a.md", "# Title\n--- \nnaïve".encode(), CheckedFile("text/markdown")),
        ("diagram", "a.pdf", pdf(
            object_stream(b"1 0 <<>>", b"/Type /Obj#53tm /Filter [ /FlateDecode ] /N 1 /First 4"),
            object_stream(b"1 0 <<>>", PLAIN + b"/K<41>"),  # the ">" is not the end of it
            stream(b"/Type/ObjStm/N 1/First 4", b"1 0 <<>>"),  # qpdf can write one with no filter
            # Any other stream may have any filter, and its text may look like a dictionary
            stream(b"/Filter [/ASCII85Decode /FlateDecode] /DecodeParms [null null]", b"Gb~>"),
            b"4 0 obj << /First 5 0 R /A << /S /Named /N /NextPage >> >> endobj",  # an outline
            stream(b"/Title (an \\( >> stream\n\\) (nested)) /ID <28> % ( <<\n", b"BT ET"),
        ), CheckedFile("application/pdf")),
        ("other", "a.txt", b"the diff --git header", CheckedFile("text/plain")),
        ("other", "a.md", b"# v2 git bundle\n\nHow the format works", CheckedFile("text/markdown")),
        ("other", "a.txt", b"LZIP is a format", CheckedFile("text/plain")),
        ("other", "a.txt", b"070701 is a part number", CheckedFile("text/plain")),
        ("other", "a.txt", b"x" * 257 + b"ustar", CheckedFile("text/plain")),
    ],
    ids=case_id,
)
def test_a_good_file_gets_its_type_from_its_content(
    kind: str, name: str, content: bytes, expected: CheckedFile
) -> None:
    assert check(kind, name, content) == expected


def test_a_whole_repo_bundle_is_accepted(bundles: dict[str, bytes]) -> None:
    assert check("repo_bundle", "repo", bundles["whole"]).media_type == "application/x-git-bundle"


# --- every kind ------------------------------------------------------------------------------


def test_a_file_that_is_not_the_one_received_is_refused() -> None:
    good, sha256 = png(), hashlib.sha256(png()).hexdigest()
    for size, digest in ((len(good) + 1, sha256), (len(good), "0" * 64)):
        with pytest.raises(FileRefused, match="file_changed"):
            file_checks.check_file("diagram", "a.png", good, size=size, sha256=digest)


def test_each_kind_has_its_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    assert MAX_BYTES == {
        "demo": 24_000_000, "diagram": 20_000_000, "other": 24_000_000, "repo_bundle": 100_000_000,
    }
    monkeypatch.setitem(MAX_BYTES, "diagram", len(png()) - 1)
    assert refusal("diagram", "a.png", png()) == "too_large"
    assert refusal("diagram", "a.png", b"") == "empty"


def test_every_refusal_says_what_to_do_next() -> None:
    assert "editor" in REFUSALS["no_duration"]  # the file may already be an mp4
    for text in REFUSALS.values():
        assert len(re.findall(r"[.](?: |$)", text)) >= 2, text  # what is wrong, then the next step


# --- passwords and tokens in text (#444) -----------------------------------------------------

# Made up, one for each shape, and split so that no scanner takes this file for a leak
SECRETS = {
    "databricks_pat": "da" + "pi" + "0123456789abcdef" * 2,
    "github_token": "gh" + "p_" + "A1b2" * 9,
    "github_fine_grained": "github_" + "pat_" + "A1b2_C3d4" * 3,
    "aws_access_key": "AK" + "IA" + "ABCD1234" * 2,
    "private_key_pem": "-----BEGIN " + "RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA7x",
    "openai_or_anthropic_key": "sk-" + "ant-" + "q7RtZ2mKx9Wb" * 3,
    "databricks_oauth_secret": "do" + "se" + "0123456789abcdef" * 2,
    "signed_token": ".".join(("ey" + "JhbGciOiJSUzI1NiJ9", "ey" + "JzdWIiOiJhY21lIn0", "c2ln" * 9)),
    "url_password": "postgresql://sync:" + "Tr0ub4dor" + "@db.example.com/main",
    "labelled_password": "password = " + "'Tr0ub4dor&3'",
    "labelled_token": "access_" + "token = " + "Zq8fK2mPw9XcV7bN4tR1",
}

OPAQUE = "Zq8fK2mPw9XcV7bN4tR1"


def test_there_is_a_made_up_secret_and_words_for_each_shape() -> None:
    names = [name for name, _ in file_checks.SECRET_SHAPES]
    assert sorted(names) == sorted(SECRETS) == sorted(file_checks.SECRET_WORDS)
    assert {name for name, _ in SECRET_PATTERNS} < set(names)


@pytest.mark.parametrize("name", SECRETS)
@pytest.mark.parametrize("ending", ["md", "txt"])
def test_a_text_file_with_a_secret_is_refused_by_its_kind(name: str, ending: str) -> None:
    text = f"# Set-up\r\n\r\nCall the API with this: {SECRETS[name]}\r\nThen wait.\r\n"
    for content in (text.encode(), b"\xef\xbb\xbf" + text.encode()):
        assert refusal("other", f"notes.{ending}", content) == f"secret_{name}"
    assert file_checks.SECRET_WORDS[name] in REFUSALS[f"secret_{name}"]


@pytest.mark.parametrize("text", [
    '"password": "Tr0ub4dor&3"', "**Password:** Tr0ub4dor", "DB_PASSWORD=Tr0ub4dor",
    "client_secret: Tr0ub4dor", "Client secret = Tr0ub4dor", "api-key: Tr0ub4dor",
    "aws_secret_access_key = wJa1rXUt/nFEMI+K7", "passphrase:Tr0ub4dor",
    "jdbc:databricks://h:443;AuthMech=3;UID=u;PWD=Tr0ub4dor",
], ids=lambda text: re.split("[:=]", text)[0])
def test_a_password_is_known_by_its_label(text: str) -> None:
    assert file_checks.secret_in(f"Use {text} here") == "labelled_password"


@pytest.mark.parametrize("text", [
    f"Authorization: Bearer {OPAQUE}", f"token: {OPAQUE}", f"API_TOKEN={OPAQUE}",
    f'"access_token": "{OPAQUE}"', f"**Secret:** {OPAQUE}", f"?token={OPAQUE}&page=1",
    f"DefaultEndpointsProtocol=https;AccountKey={OPAQUE}/{OPAQUE}==;EndpointSuffix=x",
    f"SharedAccessKeyName=Root;SharedAccessKey={OPAQUE}=", "secret: 550e8400-e29b-41d4-a716-446655",
    # Not one name, so not a token for the next page
    f"Settings page token: {OPAQUE}", f"Next token: {OPAQUE}", f"homepage token={OPAQUE}",
    f"Cursor token: {OPAQUE}",
])
def test_a_token_of_any_service_is_known_by_its_label(text: str) -> None:
    """#510: these labels are also ordinary words, so what follows may not look like words."""
    assert file_checks.secret_in(f"Use {text} here") == "labelled_token"


def test_each_secret_in_a_text_is_one_kind() -> None:
    both = f"password: {SECRETS['databricks_pat']} and token: {OPAQUE}"
    assert file_checks.kinds_in(both) == ["databricks_pat", "labelled_token"]
    assert file_checks.kinds_in("token: refreshed hourly") == []


@pytest.mark.parametrize("ending", ["\\n\"\n+ \"MIIEow", "\r\nProc-Type: 4,ENCRYPTED", ""])
def test_a_private_key_is_one_in_any_quoting(ending: str) -> None:
    assert file_checks.secret_in("-----BEGIN " + "PRIVATE KEY-----" + ending) == "private_key_pem"


# What notes about an integration really hold: nothing of it is a secret. Some are in two parts, for
# the scanners that run before a commit and a release.
ORDINARY = [
    "token = dapiXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX", "token: dapi" + "0" * 32,
    "Set DATABRICKS_TOKEN=dapi... first", "Authorization: Bearer <your-token>",
    "export TOKEN=${TOKEN}", "password: ${DB_PASSWORD_1}", "password: <your-password-1>",
    "password = os.environ['DB_PASSWORD_1']", "password = config.db.password1",
    "client_secret: {{secrets/scope1/key1}}", "PASSWORD=DB_PASSWORD_1", "api_key: YOUR_API_KEY_1",
    "Secret key: AES-256-GCM", "API key: 32-character text", "password: ********1",
    "Password: required since version 2", "The password is asked for once.",
    "gh" + "p_" + "x" * 36, "gh" + "p_YourTokenGoesHereYourToken", "AK" + "IA" + "IOSFODNN7EXAMPLE",
    "sk-" + "ant-your-key-goes-here-0123456789", "class sk-" + "estimator-doc-link-wrapper-fitted",
    "postgresql://user:" + "password@localhost:5432/db", "jdbc://token:<token1>@host",
    "https://x.example.com:8080/a@1", "postgresql://sync:" + "${PGPASSWORD1}@db/main",
    "A key starts with -----BEGIN " + "PRIVATE KEY-----.",
    "-----BEGIN " + "PRIVATE KEY-----\n<your key>\n-----END PRIVATE KEY-----",
    "-----BEGIN " + "PRIVATE KEY-----\nXXXXXXXX", "-----BEGIN " + "PRIVATE KEY-----\\n...",
    "-----BEGIN PUBLIC KEY-----\nMIIBIjANBgkqhkiG9w0", "-----BEGIN CERTIFICATE-----\nMIIBIjANB",
    hashlib.sha256(b"a").hexdigest(),
    "commit 0f3c2b1a0f3c2b1a0f3c2b1a0f3c2b1a0f3c2b1a", "sha256:" + "0123456789abcdef" * 4,
    "warehouse 1a2b3c4d5e6f7a8b", "id 5f0c6d1e-8a43-4f1b-9c55-0d2f7f9a1b3c",
    "User-Agent: PyDatabricksSqlConnector/3.1.0 (Acme_Sync/1.2)", "Acme_Sync/1.2",
    "https://docs.databricks.com/aws/en/dev-tools/auth/oauth-m2m#step-1",
    "token: refreshed hourly", "token: refreshed2hourly", "secret scopes are used",
    "secret: kv-prod-db2/key1", "secret=scope1.key2", "token: base64url-encoded",
    "access token: M2M/OAuth2.0", "Bearer authentication/2.0 is used",
    "token = x7b2k9z4(user1)", "max_tokens: 4096", "AccountKey: rotated-every-90days",
    f"page_token={OPAQUE}", f'"next_page_token": "{OPAQUE}"', f"nextPageToken: {OPAQUE}",
    f"continuation_token = {OPAQUE}", f"csrf_token={OPAQUE}", f"X-CSRF-Token: {OPAQUE}",
    f"next_token={OPAQUE}", f"cursor_token={OPAQUE}", f"cursorToken: {OPAQUE}",
    f"xsrf_token={OPAQUE}", f"next-page-token: {OPAQUE}", f"csrfToken={OPAQUE}",
    "PWD=/home/user1", "TOKEN=API_TOKEN_1",
    # #564: names that hold how a token starts, and a protein
    "task-5f0c6d1e-8a43-4f1b-9c55-0d2f7f9a1b3c", "disk-" + "0123456789abcdef" * 4,
    "risk-AssessmentReport2026FinalVersion.pdf", "task-2026-12-29T10-15-00Z-nightly-export",
    "help-desk-Ticket-2026-0042-Customer-Export", "highs_" + "0123456789abcdef" * 2,
    "my_github_pat_rotation_2026_schedule", "test_github_pat_is_refused_in_version_2",
    "MKTAYIAKQRQISFVKSHFSRQLEERLGLIEVQAPILSRVGDG" + "AK" + "IA" + "LPDAQFEVVHSLAKWKR",
    "task-CustomerOnboardingWithSharedTables2026FinalVersion.pdf",
    "task-proj-Q3-2026-Report-Final-v21",
    "task-proj-2026-12-29T10-15-00Z-export", "disk-admin-2026-12-29T10-15-00Z-export",
    "desk-admin-FY25Q3-budget-review-final", "task-None-2026Q4-open-items-list-v2",
    "risk-proj-2026Q4-budget-review-notes.txt", "Desk-ant-FY25Q3-FY26Q1-Budget-2026H2-Review",
    "task-svcacct-S12E03-2026W12-Team-10am-to-2pm-v1b2", "task-proj-Plan2026FinalV2-and-Notes-v3",
    "task-admin-5f0c6d1e-8a43-4f1b-9c55-0d2f7f9a1b3c-Final.pdf",
    "sk-" + "ant-api03-ReplaceWithKey1-example-0123",
    "gh" + "p_" + "1234567890abcdefghij1234example",
    "sk-" + "proj-1234567890abcdef1234567890-example",
    "github_" + "pat_" + "11ABCDEFG_your_token_here_2026",
    "ey" + "JhbGciOiJSUzI1NiJ9.ey" + "JzdWIiOiJhY21lIn0." + "x" * 20,
    "gh" + "p_" + "ReplaceThisToken2026example", "task-admin-v1b2c3-FY25Q3-final-list",
    "gh" + "p_" + "0123456789ABCDEFhereYOUR", "sk-" + "ant-api03-key_0123456789ABCDEF_your",
    "gh" + "p_" + "ReplaceThisWithYourOwnToken2026",
    "risk-or-v1-2026-review-of-all-shared-tables",
    "disk-Q3b2X1-2026-Review-Of-All-Tables", "MKT" + "AK" + "IA" + "LPDAQFEVVHSLAKWKR",
    "MFRGGZDFMZTWQ2LKNNWG23TPOB" + "AK" + "IA" + "OJ2XG5DVOZ3XQ6LZ" + "MFRGG",  # base32
    "overdose_" + "0123456789abcdef" * 2, "task-" + "-" * 60 + "1",
    "KEY_" + "da" + "pi" + "0" * 32, "MY_" + "AK" + "IA" + "IOSFODNN7EXAMPLE_KEY",
    "Acme_dapi_connector_2026/1.0",
]


@pytest.mark.parametrize("text", ORDINARY, ids=lambda text: text[:30])
def test_ordinary_notes_and_placeholders_pass(text: str) -> None:
    assert check("other", "notes.md", f"# Notes\n\n{text}\n".encode()) == CheckedFile(
        "text/markdown"
    )


def test_a_placeholder_does_not_hide_the_secret_after_it() -> None:
    for name, secret in SECRETS.items():
        text = "\n".join(("dapi" + "x" * 32, *ORDINARY, secret))
        assert file_checks.secret_in(text) == name


# The shapes that are known by how the token starts: no label, no "://" and no "-----" before it
GLUED = [n for n in SECRETS if not n.startswith(("labelled", "url", "private"))]


@pytest.mark.parametrize("name", GLUED)
def test_a_token_is_found_when_something_is_glued_to_it(name: str) -> None:
    """#564: "KEY_<token>" was stored as typed, and went into a package."""
    secret = SECRETS[name]
    for before, after in (
        ("KEY_", ""), ("Acme_", "/1.0"), ("token", ""), ("TOKEN", ""), ("v2", ""),
        ("\u30ad\u30fc", ""), ("", "_old"), ("", "\u3067\u3059"), ("my_token_", "_2026"),
    ):
        text = f"Use {before}{secret}{after} here"
        assert file_checks.secret_in(text) == name, (before, after)
        assert file_checks.kinds_in(text) == [name]
        left = file_checks.without_secrets(text)
        assert left is not None and left.startswith(f"Use {before}{file_checks.TAKEN_OUT}")
        assert left.endswith(" here") and secret[-6:] not in left


# What may not be left of each: of a labelled one, only the value
VALUES = {**SECRETS, "private_key_pem": "MIIEowIBAAKCAQEA7x", "url_password": "Tr0ub4dor",
          "labelled_password": "Tr0ub4dor&3", "labelled_token": OPAQUE}


# In the form of real ones, with a digit, a capital and a small letter early on
REAL = {
    "databricks_pat": SECRETS["databricks_pat"], "aws_access_key": SECRETS["aws_access_key"],
    "github_token": "gh" + "p_" + "q7RtZ2mKx9" * 4,
    "github_fine_grained": "github_" + "pat_" + "11Aq7RtZ2mKx9WbN4cVd8E_" + "q7RtZ2mKx9" * 6,
    "signed_token": SECRETS["signed_token"],
    "openai_or_anthropic_key": "sk-" + "ant-api03-" + "q7RtZ2mKx9_Wb-N4cVd8E" * 4,
}


@pytest.mark.parametrize("first", REAL)
def test_a_placeholder_word_after_a_token_or_a_sample_before_it_hides_nothing(
    first: str,
) -> None:
    secret = REAL[first]
    for text in (
        f"{secret}example", f"{secret}_redacted", f"{secret}_{'x' * 20}", f"{secret}-your-token",
        f"sk-your-key_{secret}", f"sk-{'1234567890' * 3}-example{secret}",
        "sk-" + f"your-key-goes-right-here_{secret}",
        "github_" + f"pat_your_token_goes_right_here_{secret}",
        f"ghp_{'abcdefghij' * 3}{secret}",
    ):
        assert file_checks.secret_in(text) is not None, text[:12]
        assert secret[-6:] not in (file_checks.without_secrets(text) or "")


@pytest.mark.parametrize("first", SECRETS)
def test_two_secrets_in_a_row_are_both_removed_to_their_ends(first: str) -> None:
    for second in SECRETS:
        for between in ("", "_", "-", "/", "=", "+", "!"):
            left = file_checks.without_secrets(
                f"Use KEY_{SECRETS[first]}{between}{SECRETS[second]} here")
            assert left is not None and left.startswith("Use ")
            for value in (VALUES[first], VALUES[second]):
                parts = {value[i:i + 5] for i in range(len(value) - 4)}
                assert not [p for p in parts if p in left], (second, between)


def test_a_sample_word_after_a_key_of_small_letters_and_digits_hides_nothing() -> None:
    key = "sk-" + "or-v1-" + hashlib.sha256(b"a").hexdigest()
    assert file_checks.secret_in(f"{key}_example") == "openai_or_anthropic_key"


def test_what_follows_a_token_after_a_dot_is_removed_only_as_far_as_it_can_belong_to_it() -> None:
    pat, gone = SECRETS["databricks_pat"], file_checks.TAKEN_OUT
    left = file_checks.without_secrets(pat + ".and.so.on" * 50)
    assert left is not None and left.startswith(gone) and left.count(".and.so.on") > 45
    big = ".".join(("ey" + "J" + "aB3" * 60, "ey" + "J" + "cD4" * 4000, "eF5" * 200))
    for nth, text in enumerate((
        f"{pat}_{big}", "_".join([big] * 5), f"{pat}/{big}={big}", f"{big}._{big}._{big}--{big}",
    )):
        same = file_checks.without_secrets(f"a {text} b") == f"a {gone} b"
        assert same, nth  # not the texts: pytest would compare them for minutes


def test_the_masked_parts_after_a_token_are_four_and_a_token_at_their_end_is_followed_too() -> None:
    pat, signed, gone = SECRETS["databricks_pat"], SECRETS["signed_token"], file_checks.TAKEN_OUT
    assert file_checks.without_secrets(f"see {pat}.a.b.c.d.e end") == f"see {gone}.e end"
    chain = f"{signed}.V.{signed}_{signed}"
    assert file_checks.without_secrets(f"see {chain} end") == f"see {gone} end"


def test_a_secret_inside_another_one_is_removed_with_all_of_it() -> None:
    pat, aws, signed = (
        SECRETS[k] for k in ("databricks_pat", "aws_access_key", "signed_token"))
    gone = file_checks.TAKEN_OUT
    for text, left in {
        f"KEY_{pat}_{signed}, then": f"KEY_{gone}, then",
        f"Authorization: Bearer {aws}_{signed} is": f"Authorization: Bearer {gone} is",
        f"https://user:Acme_{pat}!s3cr3tTail9x@host/x": f"https://user:{gone}@host/x",
        f"password: '{pat} and more', then": f"password: '{gone}', then",
        f"Acme_{pat}/1.0. Then": f"Acme_{gone}. Then",
        f"{pat}!{aws}": f"{gone}!{gone}",
        f"access_token = {OPAQUE}.{pat} is": f"access_token = {gone} is",
        "password: password: password = 'Tr0ub4dor'": f"password: password: password = '{gone}'",
        f"Bearer access_token = {OPAQUE}/{pat}": f"Bearer access_token = {gone}",
    }.items():
        assert file_checks.without_secrets(text) == left


@pytest.mark.parametrize("look", [file_checks.kinds_in, file_checks.without_secrets])
def test_many_secrets_take_time_in_step_with_the_size(look: Callable[[str], object]) -> None:
    def seconds(text: str) -> float:
        began = time.process_time()
        look(text)
        return time.process_time() - began

    for piece in (
        "eyJaaaaaaaaab.", SECRETS["databricks_pat"] + "! ", "token=a1B2c3D4e5", 'token="a1B2c3D4',
    ):
        times = [seconds(piece * (size // len(piece))) for size in (100_000, 1_000_000)]
        assert times[1] < 30 * max(times[0], 0.005), piece[:8]


@pytest.mark.parametrize("start", ["svcacct-", "admin-", "None-", "or-v1-"])
def test_other_kinds_of_keys_are_found_after_a_letter(start: str) -> None:
    key = "sk-" + start + ("0123456789abcdef" * 4 if start == "or-v1-" else "q7RtZ2mKx9Wb" * 4)
    assert file_checks.secret_in(f"token{key}") == "openai_or_anthropic_key"


def test_a_token_that_stands_alone_needs_no_capital() -> None:
    assert file_checks.secret_in("Use gh" + "p_" + "a1b2" * 9) == "github_token"


def test_a_name_that_ends_like_a_token_starts_does_not_hide_the_token_after_it() -> None:
    real = "sk-" + "ant-" + "a1B2" * 12
    for before in ("my_sk-with-your-long-name-", "task-with-your-long-name-", "sk-your-key-or-"):
        assert file_checks.secret_in(before + real) == "openai_or_anthropic_key"


def test_a_secret_is_found_wherever_it_is_in_a_long_text() -> None:
    edge = file_checks._SEARCH_CHARS
    for name, secret in SECRETS.items():
        for at in (edge - len(secret) - 1, edge - len(secret) // 2, edge, 2 * edge + 7):
            assert file_checks.secret_in(" " * at + secret + " " * 50) == name


@pytest.mark.parametrize("piece", [
    "a", "eyJ", "-eyJ", ".eyJaaaaaaaaaa", "sk-", "dapi", "0", "a://", "a://b:", "password",
    "password=", "-----BEGIN ", "-----BEGIN " + "PRIVATE KEY-----.", "ghp_a", " ",
    "password: xx1xxxxx ", "dapi" + "0" * 24 + " ", "token=", "bearer ", "token: a1a1-", "secret",
    "a" * 9 + "eyJ", "eyJaaaaaaaaaa.eyJaaaaaaaaaa.", "ask-", "task-ant-a", "sk-" + "-" * 30,
    "aghp_", "github_pat_", "agithub_pat_", "AKIA", "AKIAA",
], ids=lambda piece: piece[:16].strip() or "space")
def test_looking_for_secrets_takes_time_in_step_with_the_size(piece: str) -> None:
    """Hostile text cannot make it slow: ten times the text, never a hundred times the time."""
    def seconds(size: int) -> float:
        text = (piece * (size // len(piece) + 1))[:size]
        began = time.process_time()
        file_checks.secret_in(text)
        return time.process_time() - began

    assert seconds(1_000_000) < 30 * max(seconds(100_000), 0.005)


# --- code and archives -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "name", "content", "code"),
    [
        ("other", "client.py", b"print('hello')", "type_not_allowed"),
        ("other", "schema.sql", b"SELECT 1", "type_not_allowed"),
        ("other", "README", b"text", "type_not_allowed"),
        ("other", "page.svg", b"<svg/>", "type_not_allowed"),
        ("demo", "a.png", png(), "type_not_allowed"),
        ("diagram", "a.mp4", mp4(), "type_not_allowed"),
        ("diagram", "a.txt", b"text", "type_not_allowed"),
        ("other", "a.txt", b"notes\r\n\r\ndiff --git a/x b/x\r\n", "patch"),
        ("other", "a.md", b"\xef\xbb\xbfdiff --git a/x b/x\n", "patch"),
        ("other", "a.txt", b"--- a/client.py\n+++ b/client.py\n", "patch"),
        ("other", "a.txt", b"x\r--- a/client.py\r+++ b/client.py\r", "patch"),
        ("other", "a.txt", b"caf\xe9", "not_text"),
        ("other", "a.txt", b"a\0b", "not_text"),
        ("other", "a.txt", zipped(), "archive"),
        ("other", "a.txt", tarred(), "archive"),
        ("other", "a.txt", b"\x1f\x8b\x08rest", "archive"),
        ("diagram", "a.png", png() + zipped(), "archive"),
        ("diagram", "a.png", png(chunk(b"teXt", zipped())), "archive"),
        ("demo", "a.mp4", mp4(end=box(b"free", zipped(), bytes(70_000))), "archive"),
    ],
    ids=case_id,
)
def test_code_and_archives_are_refused(kind: str, name: str, content: bytes, code: str) -> None:
    assert refusal(kind, name, content) == code


def test_the_end_of_a_split_zip_is_refused_also_where_python_raises_on_it() -> None:
    last = b"PK\x05\x06\x01" + bytes(17)  # says it is disk 1, so only ``is_zipfile`` knows it
    assert refusal("diagram", "a.png", png() + last) == "archive"
    split = struct.pack("<4sLQL", b"PK\x06\x07", 1, 0, 2) + last
    assert refusal("diagram", "a.png", png() + split) in {"archive", "trailing_data"}


@pytest.mark.parametrize(
    ("kind", "name", "wrap"),
    [
        ("other", "repo.bundle", lambda bundle: bundle),
        ("other", "repo.txt", lambda bundle: bundle),
        ("diagram", "a.png", lambda bundle: png() + bundle),
        ("demo", "a.mp4", lambda bundle: mp4(end=box(b"free", bundle))),
    ],
)
def test_a_git_bundle_is_only_ever_a_repo_bundle(
    bundles: dict[str, bytes], kind: str, name: str, wrap: Callable[[bytes], bytes]
) -> None:
    assert refusal(kind, name, wrap(bundles["whole"])) == "git_bundle"


# --- pictures and pdf ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "content", "code"),
    [
        ("a.png", jpeg(), "wrong_content"),
        ("a.png", png() + b"\n", "trailing_data"),
        ("a.png", png()[:-1], "broken_file"),
        ("a.png", png()[:30], "broken_file"),
        ("a.png", png().replace(PIXEL, bytes(len(PIXEL))), "broken_file"),  # checksum is now wrong
        ("a.png", png(chunk(b"teXt") * file_checks.MAX_PARTS), "broken_file"),
        ("a.png", b"\x89PNG\r\n\x1a\n" + chunk(b"IEND"), "broken_file"),
        ("a.jpg", png(), "wrong_content"),
        ("a.jpg", jpeg() + b"\0", "trailing_data"),
        ("a.jpg", jpeg()[:-2], "broken_file"),
        ("a.jpg", jpeg()[:-1], "broken_file"),
        ("a.jpg", b"\xff\xd8\xff\xd9", "broken_file"),
        ("a.jpg", b"\xff\xd8\xff\xe0\0\x01" + jpeg()[2:], "broken_file"),  # a length under 2
        ("a.jpg", b"\xff\xd8\xff\xe0\xff\xff", "broken_file"),
        ("a.jpg", jpeg(segment(0xFE, b"") * file_checks.MAX_PARTS), "broken_file"),
        ("a.pdf", png(), "wrong_content"),
        ("a.pdf", pdf(end=b""), "broken_file"),
        ("a.pdf", pdf(end=b"%%EOF\nmore"), "trailing_data"),
        ("a.pdf", pdf(b"<< /Type /EmbeddedFile >>"), "attachment"),
        ("a.pdf", pdf(b"<< /Type /Embedded#46ile >>"), "attachment"),
        ("a.pdf", pdf(b"<< /Type /Filespec /EF << /F 5 0 R >> >>"), "attachment"),
        ("a.pdf", pdf(b"<< /Type /Filespec /EF 5 0 R >>"), "attachment"),
        ("a.pdf", pdf(object_stream(NAMES)), "attachment"),
        # No /Type, and one that nothing marks as an object stream: every stream is unpacked
        ("a.pdf", pdf(object_stream(NAMES, b"/N 1/First 4/Filter/FlateDecode")), "attachment"),
        ("a.pdf", pdf(object_stream(NAMES, b"/Filter/FlateDecode")), "attachment"),
        ("a.pdf", pdf(object_stream(bytes(1 << 20) + NAMES, b"/Filter/FlateDecode")), "attachment"),
        ("a.pdf", pdf(object_stream(bytes((1 << 20) - 25) + NAMES, b"/X/Y")), "attachment"),
        ("a.pdf", pdf(object_stream(b"1 0 <</#45mbeddedFiles 5 0 R>>")), "attachment"),
        ("a.pdf", pdf(object_stream(b"1 0 <</#45#46<</F 5 0 R>>>>")), "attachment"),
        ("a.pdf", pdf(object_stream(b"1 0 <</Subtype/#46ileAttachment>>")), "attachment"),
        ("a.pdf", pdf(object_stream(b"1 0 <</Subtype/FileAttachment>>")), "attachment"),
        ("a.pdf", pdf(object_stream(b"1 0 <</Subtype/FileAttachmen#74>>")), "attachment"),
        # An escaped name among many codes of letters, and among many names
        ("a.pdf", pdf(object_stream(b"1 0 /Embedded#46ile " + b"#4a" * 50)), "attachment"),
        ("a.pdf", pdf(object_stream(b"1 0 " + b"/E " * 50 + b"/Embedded#46ile")), "attachment"),
        ("a.pdf", pdf(object_stream(b"1 0 " + b"/EF " * 50 + b"/EF\n5 0 R")), "attachment"),
        # Inside another stream, where a reader can still be pointed to
        ("a.pdf", pdf(stream(b"/Length 99", object_stream(NAMES))), "attachment"),
        # Words that look like the start of the data, before the real one
        ("a.pdf", pdf(object_stream(NAMES, PLAIN + b"/T (stream\n)")), "attachment"),
        ("a.pdf", pdf(object_stream(NAMES, PLAIN + b"% >>stream\n")), "attachment"),
        ("a.pdf", pdf(object_stream(NAMES, PLAIN + b"/T (>>stream\nendstream)")), "attachment"),
        # Any filter but plain deflate
        ("a.pdf", pdf(stream(
            b"/Type/ObjStm/N 1/First 4/Filter[/ASCIIHexDecode/FlateDecode]",
            zlib.compress(NAMES).hex().encode())), "pdf_unreadable"),
        ("a.pdf", pdf(stream(
            b"/N 1/First 4/Filter[/ASCIIHexDecode/FlateDecode]",
            zlib.compress(NAMES).hex().encode())), "pdf_unreadable"),
        ("a.pdf", pdf(object_stream(
            zlib.compress(NAMES), b"/Type/ObjStm/N 1/First 4/Filter[/FlateDecode/FlateDecode]")),
         "pdf_unreadable"),
        ("a.pdf", pdf(object_stream(b"1 0 x", PLAIN + b"/Filter/LZWDecode")), "pdf_unreadable"),
        ("a.pdf", pdf(object_stream(b"1 0 x", b"/Type/ObjStm/Filter 5 0 R")), "pdf_unreadable"),
        ("a.pdf", pdf(object_stream(b"1 0 x", b"/Type/ObjStm/Filter/Fl")), "pdf_unreadable"),
        ("a.pdf", pdf(stream(b"/Type/ObjStm/N 1/First 4", NAMES)), "attachment"),  # no filter
        # A hex string does not end the dictionary; without it this one would not be looked at
        *(("a.pdf", pdf(stream(UNLABELLED + entry, b"1 0 x")), "pdf_unreadable")
          for entry in (b"/K<41>", b"/K<>", b"/P<</K<41>>>", b"/K<4%1>", b"/K<41", b"/K 1> ")),
        ("a.pdf", pdf(stream(b"/#4e 1/#46irst 4/#46ilter/LZWDecode", b"1 0 x")), "pdf_unreadable"),
        ("a.pdf", pdf(b"5 0 obj <</N 1/First 4/Filter/FlateDecode>> endobj"), "pdf_unreadable"),
        ("a.pdf", pdf(object_stream(b"1 0 x", PLAIN + b"/DecodeParms<</Predictor 12>>")),
         "pdf_unreadable"),
        ("a.pdf", pdf(stream(PLAIN, b"not deflate")), "pdf_unreadable"),
        ("a.pdf", pdf(stream(PLAIN, zlib.compress(b"1 0 x")[:-6])), "pdf_unreadable"),
        ("a.pdf", pdf(object_stream(b"\x02\x01\x05")), "pdf_unreadable"),
        ("a.pdf", pdf(stream(PLAIN, zlib.compress(b"1 0 x"), b" % note\n")), "pdf_unreadable"),
        ("a.pdf", pdf(stream(b"/N 1/First 4/Filter/Any", b"1 0 x", b" %\n")), "pdf_unreadable"),
        ("a.pdf", pdf(b"5 0 obj << /Type /ObjStm >>"), "pdf_unreadable"),
        ("a.pdf", pdf(b"5 0 obj << /Title (never closed >>"), "pdf_unreadable"),
        ("a.pdf", pdf(b"5 0 obj << /Kids [ "), "pdf_unreadable"),
        ("a.pdf", pdf(b"<< /Root 1 0 R /Encrypt 5 0 R >>"), "pdf_locked"),
    ],
    ids=case_id,
)
def test_a_broken_or_loaded_document_is_refused(name: str, content: bytes, code: str) -> None:
    assert refusal("diagram", name, content) == code


def test_what_a_pdf_unpacks_to_is_limited(monkeypatch: pytest.MonkeyPatch) -> None:
    assert file_checks.MAX_UNPACKED_BYTES > 80 * 3840 * 2160 * 3  # a deck of 80 4K screenshots
    page = picture(bytes(6000))
    monkeypatch.setattr(file_checks, "MAX_UNPACKED_BYTES", 10_000)
    assert refusal("diagram", "a.pdf", pdf(page, page)) == "pdf_too_detailed"  # one limit
    assert "JPEG" in REFUSALS["pdf_too_detailed"]  # those are not unpacked, so it does help
    assert check("diagram", "a.pdf", pdf(page)).media_type == "application/pdf"


def picture(pixels: bytes) -> bytes:
    return stream(b"/Subtype/Image/Filter/FlateDecode", zlib.compress(pixels))


@pytest.mark.parametrize(
    "pixels",
    [
        b"/" * 300_000,  # #2f2f2f
        # Every pixel spells the start of a name: "/E" in navy, "/EF", "/Em", "/#4" and so on
        *(bytes.fromhex(colour) * 100_000
          for colour in ("1b2f45", "2f4546", "2f456d", "2f4523", "2f4669", "2f4623", "2f2334")),
        bytes.fromhex("233645" * 50_000 + "1b2f45" * 50_000),  # codes of letters next to names
        (b"/#" * 522 + b"#45") * 280,
    ],
    ids=case_id,
)
def test_no_colour_uses_up_the_limits(pixels: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    content = pdf(picture(pixels + b"/EF 1"))  # with one near match
    monkeypatch.setattr(file_checks, "MAX_UNPACKED_BYTES", len(pixels) + 1000)
    monkeypatch.setattr(file_checks, "MAX_PDF_SEARCH", len(pixels) + 2000)
    assert check("diagram", "a.pdf", content).media_type == "application/pdf"


def test_a_dark_deck_of_two_colours_is_accepted() -> None:
    """12 screenshots in 4K, stored without a predictor, as Chrome prints them."""
    navy, slate = bytes.fromhex("1b2f45"), bytes.fromhex("233645")
    # The edge of a white letter: every blend of the two colours
    edge = b"".join(bytes(c + (255 - c) * step // 40 for c in navy) for step in range(41))
    row = (navy * 47 + slate * 40 + edge) * 30
    assert len(row) == 3840 * 3
    page = picture(row * 2160)
    assert check("diagram", "a.pdf", pdf(*[page] * 12)).media_type == "application/pdf"


@pytest.mark.parametrize(
    ("wrap", "data"),
    [
        (picture, b"/EF 1 " * 2000),
        (picture, b"/EF " * 2000),  # also a flat colour in CMYK: a limit named in the note
        (picture, b"/EF" * 400_000),  # one more pass over everything
        (object_stream, b"/EF 1 " * 2000),
        (object_stream, (b"/#" * 522 + b"#45") * 5),
        (object_stream, b"/FileAttachmen" * 20_000),
    ],
    ids=case_id,
)
def test_every_search_that_is_slow_counts(
    wrap: Callable[[bytes], bytes], data: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The limit is reached by the work, long before the size."""
    content = pdf(wrap(b"1 0 " + data))
    assert check("diagram", "a.pdf", content).media_type == "application/pdf"
    monkeypatch.setattr(file_checks, "MAX_PDF_SEARCH", 1_000_000)
    assert refusal("diagram", "a.pdf", content) == "pdf_too_detailed"


def test_the_work_limit_fits_a_large_tagged_pdf_and_a_few_seconds() -> None:
    # One of 22 MB with nothing packed needs 190 million; 300 million take 3 to 4 s
    assert file_checks.MAX_PDF_WORK == 300_000_000


def test_dictionaries_inside_each_other_do_not_take_quadratic_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    nested = b"1 0 obj<<" * 200 + b">>" * 200
    assert check("diagram", "a.pdf", pdf(nested)).media_type == "application/pdf"
    monkeypatch.setattr(file_checks, "MAX_PDF_WORK", 1_000_000)
    assert refusal("diagram", "a.pdf", pdf(nested)) == "pdf_unreadable"


def test_streams_inside_each_other_are_not_read_again_and_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each of 300 streams runs to the end of the file, and unpacks to almost nothing."""
    fed = 0

    class Counting:
        def __init__(self) -> None:
            self.real = REAL_INFLATER()

        def __getattr__(self, name: str) -> object:
            return getattr(self.real, name)

        def decompress(self, data: bytes, limit: int) -> bytes:
            nonlocal fed
            out = self.real.decompress(data, limit)
            fed += len(data) - len(self.real.unconsumed_tail)
            return out

    REAL_INFLATER = zlib.decompressobj
    monkeypatch.setattr(zlib, "decompressobj", Counting)
    start = b"stream\n\x78\x01"
    stored = b"\0" + struct.pack("<HH", len(start), len(start) ^ 0xFFFF) + start
    content = pdf(start + stored * 299 + b"\0\0\0\xff\xff" * 100_000)
    assert refusal("diagram", "a.pdf", content) == "pdf_unreadable"
    assert fed < 8 * len(content)  # 300 times without the limit


def test_splitting_a_dictionary_into_words_is_limited(monkeypatch: pytest.MonkeyPatch) -> None:
    """50 dictionaries inside each other, so that the same 10,000 names are split 50 times."""
    monkeypatch.setattr(file_checks, "MAX_PDF_WORK", 5_000_000)
    for names in (b"/First" + b"/a" * 10_000, b"/" + b"#41" * 10_000):
        assert check("diagram", "a.pdf", pdf(b"obj<<" + names + b">>")).media_type
        nested = b"obj<<" * 50 + names + b">>" * 50
        assert refusal("diagram", "a.pdf", pdf(nested)) == "pdf_unreadable"


def test_data_that_fails_to_unpack_counts_as_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(file_checks, "MAX_PDF_READS", 0)  # leaves 1 MiB; a failed start reads 4 KB
    broken = b"stream\n\x78\x01\xff"
    padding = b"a" * 4096
    assert check("diagram", "a.pdf", pdf(broken * 200 + padding)).media_type == "application/pdf"
    assert refusal("diagram", "a.pdf", pdf(broken * 300 + padding)) == "pdf_unreadable"


def test_one_huge_dictionary_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(file_checks, "MAX_PDF_DICTIONARY_BYTES", 1000)
    huge = b"1 0 obj<<" + b"/a 1" * 300 + b">>"
    assert refusal("diagram", "a.pdf", pdf(huge)) == "pdf_unreadable"


def test_the_number_of_unpacked_streams_is_limited(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(file_checks, "MAX_PARTS", 2)
    small = object_stream(b"1 0 x")
    assert check("diagram", "a.pdf", pdf(small, small)).media_type == "application/pdf"
    assert refusal("diagram", "a.pdf", pdf(small, small, small)) == "pdf_unreadable"


# --- clips -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "content", "code"),
    [
        ("a.mp4", webm(), "wrong_content"),
        ("a.mp4", mp4()[:-1], "broken_file"),
        ("a.mp4", mp4(end=b"\0\0\0"), "broken_file"),
        ("a.mp4", mp4(end=b"extra bytes"), "broken_file"),
        ("a.mp4", mp4(end=b"\0\0\0\0free"), "broken_file"),  # "to the end": hides what follows
        ("a.mp4", mp4(end=b"\0\0\0\x01free" + bytes(8)), "broken_file"),  # a size of nothing
        ("a.mp4", mp4(end=b"\0\0\0\x01free" + b"\xff" * 8), "broken_file"),
        ("a.mp4", mp4(end=b"\0\0\0\x01free"), "broken_file"),
        ("a.mp4", mp4(end=box(b"free") * file_checks.MAX_PARTS), "broken_file"),
        ("a.mp4", mp4(end=mp4()), "broken_file"),  # two films in one file
        ("a.mp4", mp4()[:20], "broken_file"),
        ("a.mp4", box(b"ftyp", b"isom", bytes(4)) + box(b"mdat"), "no_duration"),
        ("a.mp4", mp4(header=box(b"free")), "no_duration"),
        ("a.mp4", mp4(header=box(b"mvhd")), "no_duration"),
        ("a.mp4", mp4(header=mvhd(0)), "no_duration"),
        ("a.mp4", mp4(header=mvhd(5400, scale=0)), "no_duration"),
        ("a.mp4", mp4(header=mvhd(0xFFFFFFFF, scale=90_000)), "no_duration"),
        ("a.mp4", mp4(header=mvhd(86_401, scale=1)), "no_duration"),
        ("a.mp4", mp4(track(b"soun")), "no_video"),
        ("a.webm", mp4(), "wrong_content"),
        ("a.webm", webm(header=element("1a45dfa3", element("4282", b"matroska"))), "wrong_content"),
        ("a.webm", webm() + b"\0", "trailing_data"),
        ("a.webm", webm()[:-1], "broken_file"),
        ("a.webm", EBML, "broken_file"),
        ("a.webm", EBML[:9], "broken_file"),
        ("a.webm", webm(b"\0"), "broken_file"),  # an id that never ends
        ("a.webm", webm(b"\xec\0"), "broken_file"),  # a size that never ends
        ("a.webm", webm(info(), element("ec") * file_checks.MAX_PARTS), "broken_file"),
        ("a.webm", webm(element("1654ae6b", VIDEO)), "no_duration"),
        ("a.webm", webm(info(None), element("1654ae6b", VIDEO)), "no_duration"),
        ("a.webm", webm(info(0.0), element("1654ae6b", VIDEO)), "no_duration"),
        ("a.webm", webm(info(-1.0), element("1654ae6b", VIDEO)), "no_duration"),
        ("a.webm", webm(info(float("nan")), element("1654ae6b", VIDEO)), "no_duration"),
        ("a.webm", webm(info(float("inf")), element("1654ae6b", VIDEO)), "no_duration"),
        ("a.webm", webm(element("1549a966", element("4489", b"abc")), VIDEO), "no_duration"),
        ("a.webm", webm(info(), element("1654ae6b", SOUND)), "no_video"),
        ("a.webm", webm(info(), element("1654ae6b", VIDEO), LIVE_CLUSTER, element("1941a469")),
         "attachment"),
        ("a.webm",
         webm(info(), element("1654ae6b", VIDEO), LIVE_CLUSTER, b"junk", size=UNKNOWN_SIZE),
         "broken_file"),
        # What a browser records for an hour: more blocks than the limit, and no length
        ("a.webm",
         webm(info(None), LIVE_CLUSTER, element("a3") * file_checks.MAX_PARTS, size=UNKNOWN_SIZE),
         "no_duration"),
        # Only a cluster may leave its size open
        ("a.webm", webm(info(), element("1654ae6b", VIDEO), element("ec", size=UNKNOWN_SIZE)),
         "broken_file"),
        ("a.webm", webm(info(), element("1654ae6b", VIDEO), element("1941a469")), "attachment"),
    ],
    ids=case_id,
)
def test_a_clip_that_cannot_be_trusted_is_refused(name: str, content: bytes, code: str) -> None:
    assert refusal("demo", name, content) == code
    assert refusal("other", name, content) == code


# --- repo bundles ---------------------------------------------------------------------------


def test_a_bundle_that_is_not_the_whole_repo_is_refused(bundles: dict[str, bytes]) -> None:
    whole = bundles["whole"]
    partial_clone = whole.replace(
        b"# v2 git bundle\n", b"# v3 git bundle\n@object-format=sha1\n@filter=blob:none\n"
    )
    for content, code in (
        (bundles["part"], "bundle_incomplete"),
        (partial_clone, "bundle_incomplete"),
        (zipped(), "not_a_bundle"),
        (whole[:-1], "broken_bundle"),
        (whole + b"\0", "broken_bundle"),
        (whole.partition(b"\n\n")[0], "broken_bundle"),
        (b"# v2 git bundle\n\n" + whole.partition(b"\n\n")[2], "broken_bundle"),  # no branch
        (whole.replace(b" refs/", b"\0refs/"), "broken_bundle"),  # only git itself notices
        (b"# v2 git bundle\n" + b"x\n" * file_checks.MAX_BUNDLE_HEADER_BYTES, "broken_bundle"),
    ):
        assert refusal("repo_bundle", "repo.bundle", content) == code


def test_a_bundle_that_does_not_say_what_is_current_is_told_how_to(
    bundles: dict[str, bytes],
) -> None:
    """The reviewer reads the bundle's ``HEAD``, so without one it would have nothing to read."""
    assert refusal("repo_bundle", "repo.bundle", bundles["headless"]) == "bundle_no_head"
    assert "HEAD --all" in file_checks.REFUSALS["bundle_no_head"]


def test_a_slow_or_missing_git_is_not_the_files_fault(
    bundles: dict[str, bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    for error in (subprocess.TimeoutExpired("git", 1), FileNotFoundError("git")):

        def fail(*args: object, _error: Exception = error, **kwargs: object) -> bytes:
            raise _error

        monkeypatch.setattr(file_checks, "_git", fail)
        with pytest.raises(TemporaryFailure, match="git_unavailable"):
            check("repo_bundle", "repo.bundle", bundles["whole"])


def test_the_quarantine_is_removed(
    bundles: dict[str, bytes], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    check("repo_bundle", "repo.bundle", bundles["whole"])
    refusal("repo_bundle", "repo.bundle", bundles["whole"].replace(b" refs/", b"\0refs/"))
    assert list(tmp_path.iterdir()) == []
