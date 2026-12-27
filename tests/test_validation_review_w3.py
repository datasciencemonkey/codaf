"""TDD (#371): the read-only code reviewer. Real git, a scripted model, no outside network."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from codaf.evidence.tree import HeadTree, TreeLimits, _write_commit_tree
from codaf.validation.findings import Citation, Finding, check_finding


def _git(cwd: Path, *args: str) -> str:
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.run(  # noqa: S603
        ["git", "-c", "user.name=t", "-c", "user.email=t@e", *args],  # noqa: S607
        cwd=cwd, env=env, capture_output=True, text=True, check=True,
    ).stdout.strip()


def _commit(work: Path, files: dict[str, str], *, submodule: str | None = None) -> str:
    """Commit ``files`` in ``work`` (created on first use) and return the full sha."""
    if not work.exists():
        _git(work.parent, "init", "-q", "-b", "main", str(work))
    for rel, text in files.items():
        path = work / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    _git(work, "add", "-A", "-f")
    if submodule:
        _git(work, "update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},{submodule}")
    _git(work, "commit", "-qm", "c", "--allow-empty")
    return _git(work, "rev-parse", "HEAD")


def _tree(tmp: Path, files: dict[str, str], *, submodule: str | None = None,
          limits: TreeLimits | None = None) -> HeadTree:
    commit = _commit(tmp / "work", files, submodule=submodule)
    dest = tmp / "tree"
    dest.mkdir()
    return _write_commit_tree(
        tmp / "work" / ".git", tmp, commit, dest, limits or TreeLimits(max_file_bytes=1000)
    )


def test_a_commit_tree_names_every_unread_source_path(tmp_path: Path) -> None:
    generated = {f"dist/chunk{i}.js": "x\n" for i in range(60)}  # past the 50 ``skipped`` lists
    tree = _tree(
        tmp_path,
        {
            "app.py": "A = 1\n", "big.py": "x" * 2000, "logo.png": "x" * 2000,
            "data.csv": "x" * 2000, "build/tool": "x\n", "dist/logo.png": "x\n",
            "node_modules/a/README.md": "x\n", **generated,
        },
        submodule="sdk",
    )
    assert tree.files == 1
    assert set(tree.unread_source) == {"big.py", "build/tool", "sdk", *generated}
    assert (len(tree.skipped), tree.skipped_total) == (50, 67)


def test_a_tree_of_deep_directories_stops_at_the_directory_cap(tmp_path: Path) -> None:
    tree = _tree(tmp_path, {"a/b/c/one.py": "1\n", "d/e/f/two.py": "2\n"},
                 limits=TreeLimits(max_dirs=4))
    assert (tree.files, tree.truncated, tree.unread_source) == (1, True, ("d/e/f/two.py",))
    assert not (tree.root / "d").exists()


# --- findings ---------------------------------------------------------------------------------

UA = '    client.with_product("acme", "1.0")'
FILES = {"app.py": f"def main():\n{UA}\n\n", "blob.bin": "a\0b\n"}


def _finding(observation: str = "supports", *cites: tuple[str, int, str]) -> Finding:
    citations = [Citation(path=p, line=n, text=t) for p, n, t in cites]
    return Finding(observation=observation, reasoning="because", citations=citations)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "cites",
    [
        [("app.py", 2, 'client.with_product("other", "1.0")')],  # made up
        [("app.py", 1, UA)],  # the right words on the wrong line
        [("app.py", 2, UA), ("app.py", 99, "x")],  # one true citation does not carry a false one
        [("app.py", 2, UA.strip())],  # not that line as it is in the commit
        [("../work/app.py", 2, UA)],  # not a path of the commit
        [("app.py", 3, "")],  # a blank line proves nothing
        [("blob.bin", 1, "a\0b")],  # not text
        [],
    ],
)
def test_a_citation_that_is_not_in_the_commit_is_unusable(
    tmp_path: Path, cites: list[tuple[str, int, str]]
) -> None:
    observation, evidence = check_finding(
        _tree(tmp_path, FILES), _finding("supports", *cites), searched=["product"]
    )
    assert observation == "unusable"
    assert evidence["citations"] == [
        {"path": p, "line": n, "text": t} for p, n, t in cites if (p, n, t) == ("app.py", 2, UA)
    ]


@pytest.mark.parametrize(
    ("unread", "submodule", "expected"),
    [
        ({}, "sdk", "not_found"),
        ({"dist/app.js": "x"}, None, "not_found"),
        ({"build/tool": "x"}, None, "not_found"),
        ({"hidden.py": "evil()\0"}, None, "not_found"),  # written, but no reader can show it
        ({"logo.png": "x" * 2000}, None, "supports"),
    ],
)
def test_unread_code_turns_supports_into_not_found(
    tmp_path: Path, unread: dict[str, str], submodule: str | None, expected: str
) -> None:
    tree = _tree(tmp_path, {**FILES, **unread}, submodule=submodule)
    cite = ("app.py", 2, UA)
    observation, evidence = check_finding(tree, _finding("supports", cite), searched=[])
    assert observation == expected
    assert evidence["not_read"] == ([] if expected == "supports" else [submodule or [*unread][0]])
    assert evidence["not_read_total"] == 1
    # unread code cannot take back what the read code shows
    assert check_finding(tree, _finding("contradicts", cite), searched=[])[0] == "contradicts"


def test_not_found_needs_a_search_and_stored_text_holds_no_secret(tmp_path: Path) -> None:
    line = f'TOKEN = "{"ghp_" + "a" * 36}"'
    tree = _tree(tmp_path, {"app.py": line + "\n"})
    assert check_finding(tree, _finding("not_found"), searched=[])[0] == "unusable"
    assert check_finding(tree, _finding("not_found"), searched=["token"])[0] == "not_found"
    finding = Finding(observation="contradicts", reasoning=f"see {line}\0",
                      citations=[Citation(path="app.py", line=1, text=line)])
    observation, evidence = check_finding(tree, finding, searched=["\ud800"])
    assert observation == "contradicts"
    assert evidence["citations"][0]["text"] == 'TOKEN = "[REDACTED]"'
    assert evidence["reasoning"] == 'see TOKEN = "[REDACTED]"\ufffd'
    json.dumps(evidence, ensure_ascii=False).encode()  # no lone surrogate reaches Postgres
