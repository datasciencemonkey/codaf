"""TDD (#371): the read-only code reviewer. Real git, a scripted model, no outside network."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from codaf.evidence.tree import HeadTree, TreeLimits, _write_commit_tree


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
