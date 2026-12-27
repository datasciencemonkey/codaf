"""The two child processes that read a partner's code, which may be hostile (#394).

Each is started by its own launcher with its real flags, environment and limits. Only the step
that reads the code is replaced, by one that says what it finds inside.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from codaf.evidence import runner
from codaf.skills.partner import Track
from codaf.source_tree.tree import EvidenceTreeError, TreeLimits
from codaf.validation import repo_source

GIB = 2**30
INSIDE = """
import mmap, os, resource, sys
import {module} as child
def refused(size):  # reserved and never used, so it needs no memory
    try:
        mmap.mmap(-1, size).close()
    except OSError:
        return True
    return False
child.{step} = lambda spec: {answer}
raise SystemExit(child.main())
"""


async def _review(tmp_path: Path) -> dict[str, Any]:
    (tmp_path / "work").mkdir()
    return await repo_source._run_child(tmp_path / "work", "unused", None, TreeLimits(), 60)


async def _evidence(tmp_path: Path) -> dict[str, Any]:
    spec = runner.EvidenceSpec(
        origin_bare_path=tmp_path, bundle_path=tmp_path, expected_bundle_sha256="", base_sha="",
        branch="", work_dir=tmp_path / "work", track=Track.MCPM, run_id="", repo="", pr_url=None,
    )
    return await runner.build_evidence_in_subprocess(spec, timeout=60)


CHILDREN = pytest.mark.parametrize(
    ("module", "step", "start"),
    [(repo_source, "_read", _review), (runner, "build_evidence", _evidence)],
    ids=["review", "evidence"],
)


def _inside(monkeypatch: pytest.MonkeyPatch, module: Any, step: str, answer: str) -> None:
    real = asyncio.create_subprocess_exec
    code = INSIDE.format(module=module.__name__, step=step, answer=answer)

    async def spawn(*argv: str, **options: Any) -> asyncio.subprocess.Process:
        *command, launcher = argv
        path, _, start = launcher.partition("from codaf.")  # keep how it finds the app's code
        assert start.endswith("import main; raise SystemExit(main())")
        return await real(*command, path + code, **options)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)


@CHILDREN
async def test_a_child_sees_no_secret_and_imports_nothing_from_its_folder(
    module: Any, step: str, start: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABRICKS_CLIENT_SECRET", "fake-app-secret")
    _inside(monkeypatch, module, step,
            '{"env": dict(os.environ), "isolated": sys.flags.isolated, "path": sys.path}')
    got = await start(tmp_path)
    assert "fake-app-secret" not in str(got)
    assert set(got["env"]) == {"PATH", "LANG"}
    assert got["isolated"] == 1 and "" not in got["path"]


@CHILDREN
async def test_a_child_cannot_take_or_get_back_more_than_its_limits(
    module: Any, step: str, start: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _inside(monkeypatch, module, step,
            '{"small": refused(2**20), "over": refused(2 * 2**30),'
            ' "space": resource.getrlimit(resource.RLIMIT_AS),'
            ' "file": resource.getrlimit(resource.RLIMIT_FSIZE)}')
    got = await start(tmp_path)
    assert (got["small"], got["over"]) == (False, True)
    assert got["space"] == [2 * GIB, 2 * GIB]  # the hard limit too: a soft one can be raised
    if module is repo_source:  # it downloads; the evidence child reads what is already here
        assert got["file"] == [repo_source.MAX_DOWNLOAD_BYTES] * 2


@CHILDREN
async def test_a_child_that_answers_too_much_is_refused(
    module: Any, step: str, start: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _inside(monkeypatch, module, step, '{"long": "x" * 200}')
    monkeypatch.setattr(module, "MAX_RESULT_BYTES", 100)
    with pytest.raises((repo_source.RepoSourceError, EvidenceTreeError)) as caught:
        await start(tmp_path)
    assert str(caught.value) in (
        repo_source.PROBLEMS["too_many_files"], "evidence build produced too much output",
    )
