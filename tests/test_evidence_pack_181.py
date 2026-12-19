"""TDD (#181): the per-run evidence pack, built in the app from the published commit.

Real git (bare origin + agent bundle), the vendored ``validate_pwaf`` and no network.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
from pathlib import Path

import pytest

from codaf.evidence import (
    EvidenceTreeError,
    TreeLimits,
    build_evidence_pack,
    materialize_head_tree,
    run_validate_pwaf,
    user_agent_proof,
)
from codaf.evidence.runner import (
    EvidenceSpec,
    build_evidence_in_subprocess,
    child_env,
)
from codaf.evidence.templates import TEMPLATES, evidence_file_names
from codaf.skills.partner import Track

GOOD_CONNECTOR = {
    "connector.py": (
        'import os\nAPP_AUTH_TYPE = os.environ["APP_AUTH_TYPE"]\n'
        'MODES = ["pat", "oauth_m2m", "u2m_custom_oauth_app", "u2m_token_env"]\n'
        'useragent.with_product("acme-connector", "1.2.0")\n'
    ),
    "run_tests.sh": "#!/bin/sh\nenv -i APP_AUTH_TYPE=pat python main.py\n"
    "echo RESULT: connector=acme status=ok\n",
    ".env.template": "DATABRICKS_HOST=\nDATABRICKS_TOKEN=\nDATABRICKS_CLIENT_ID=\n"
    "DATABRICKS_CLIENT_SECRET=\n",
    "build_report.md": "# Build report\nAll four auth types pass.\n",
}


def _git(cwd: Path, *args: str) -> str:
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.run(  # noqa: S603
        ["git", "-c", "user.name=t", "-c", "user.email=t@e", *args],  # noqa: S607
        cwd=cwd, env=env, capture_output=True, text=True, check=True,
    ).stdout.strip()


class _Repo:
    """A bare origin with a base commit, plus an agent commit shipped as a bundle."""

    def __init__(self, tmp: Path, base_files: dict[str, str]) -> None:
        self.tmp = tmp
        self.bare = tmp / "origin.git"
        _git(tmp, "init", "-q", "--bare", "-b", "main", str(self.bare))
        self.work = tmp / "work"
        _git(tmp, "clone", "-q", str(self.bare), str(self.work))
        self._write(base_files)
        _git(self.work, "add", "-A")
        _git(self.work, "commit", "-qm", "base")
        _git(self.work, "push", "-q", "origin", "main")
        self.base = _git(self.work, "rev-parse", "HEAD")

    def _write(self, files: dict[str, str]) -> None:
        for rel, text in files.items():
            path = self.work / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)

    def bundle(self, files: dict[str, str], *, symlinks: dict[str, str] | None = None,
               gitlink: str | None = None) -> tuple[Path, str]:
        _git(self.work, "checkout", "-qB", "codaf/7-run", self.base)
        self._write(files)
        for rel, target in (symlinks or {}).items():
            (self.work / rel).symlink_to(target)
        _git(self.work, "add", "-A")
        if gitlink:
            _git(self.work, "update-index", "--add", "--cacheinfo", f"160000,{self.base},{gitlink}")
        _git(self.work, "commit", "-qm", "agent")
        out = self.tmp / "result.bundle"
        _git(self.work, "bundle", "create", "-q", str(out), f"{self.base}..codaf/7-run")
        return out, hashlib.sha256(out.read_bytes()).hexdigest()

    def tree(self, bundle: Path, sha: str, dest: Path, **kw: object):  # noqa: ANN201
        return materialize_head_tree(
            origin_bare_path=self.bare, bundle_path=bundle, expected_bundle_sha256=sha,
            base_sha=self.base, branch="codaf/7-run", dest=dest, **kw,  # type: ignore[arg-type]
        )


def test_head_tree_holds_only_regular_files_within_the_caps(tmp_path: Path) -> None:
    repo = _Repo(tmp_path, {"README.md": "base\n", "node_modules/x/index.js": "skip me\n"})
    bundle, sha = repo.bundle(
        {"src/a.py": "A = 1\n", "big.bin": "x" * 2048, "dir/b.txt": "b\n"},
        symlinks={"leak": "/etc/passwd"},
        gitlink="vendored-sub",
    )
    tree = repo.tree(bundle, sha, tmp_path / "tree", limits=TreeLimits(max_file_bytes=1024))
    written = sorted(p.relative_to(tree.root).as_posix() for p in tree.root.rglob("*")
                     if p.is_file())
    assert written == ["README.md", "dir/b.txt", "src/a.py"]
    assert not any(p.is_symlink() for p in tree.root.rglob("*"))
    assert dict(tree.skipped) == {
        "big.bin": "larger than 1024 bytes",
        "leak": "symlink",
        "node_modules/x/index.js": "excluded directory",
        "vendored-sub": "submodule",
    }
    assert tree.head_sha == _git(repo.work, "rev-parse", "codaf/7-run")
    assert oct((tree.root / "src/a.py").stat().st_mode & 0o777) == "0o600"


@pytest.mark.parametrize("problem", ["sha", "branch", "dest_exists"])
def test_head_tree_refuses_a_mismatched_or_unsafe_request(tmp_path: Path, problem: str) -> None:
    repo = _Repo(tmp_path, {"README.md": "base\n"})
    bundle, sha = repo.bundle({"a.py": "A = 1\n"})
    dest = tmp_path / "tree"
    kwargs: dict[str, object] = {}
    if problem == "sha":
        sha = "0" * 64
    elif problem == "branch":
        kwargs["branch"] = "other"
    else:
        dest.mkdir()
    with pytest.raises(EvidenceTreeError):
        materialize_head_tree(
            origin_bare_path=repo.bare, bundle_path=bundle, expected_bundle_sha256=sha,
            base_sha=repo.base, branch=str(kwargs.get("branch", "codaf/7-run")), dest=dest,
        )


def test_head_tree_stops_at_the_file_count_cap(tmp_path: Path) -> None:
    repo = _Repo(tmp_path, {f"f{i}.txt": str(i) for i in range(5)})
    bundle, sha = repo.bundle({"g.txt": "g"})
    tree = repo.tree(bundle, sha, tmp_path / "tree", limits=TreeLimits(max_files=3))
    assert tree.files == 3 and tree.truncated


def test_validate_pwaf_runs_on_the_built_tree_and_hides_its_path(tmp_path: Path) -> None:
    root = tmp_path / "tree"
    root.mkdir()
    for rel, text in GOOD_CONNECTOR.items():
        (root / rel).write_text(text)
    result = run_validate_pwaf(root)
    assert result["overall"] == "PASS", result["checks"]
    assert result["connector_dir"] == "."
    assert str(tmp_path) not in json.dumps(result)
    (root / "run_tests.sh").unlink()
    assert run_validate_pwaf(root)["overall"] == "FAIL"


@pytest.mark.parametrize(
    ("source", "found", "text"),
    [
        ('w = WorkspaceClient()\nuseragent.with_partner("acme")\n', True,
         'useragent.with_partner("acme")'),
        ("conn = connect(userAgentEntry='acme/1.0')‮\x1b[31m\n", True,
         "conn = connect(userAgentEntry='acme/1.0')[31m"),
        ("print('no telemetry here')\n", False, None),
    ],
)
def test_user_agent_proof_lists_where_the_user_agent_is_set(
    tmp_path: Path, source: str, found: bool, text: str | None
) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "c.py").write_text(source)
    proof = user_agent_proof(tmp_path)
    assert proof["found"] is found
    if found:
        [hit] = proof["hits"]
        assert hit == {"path": "src/c.py", "line": source.splitlines().index(
            next(ln for ln in source.splitlines() if "ser" in ln.lower() and "gent" in ln)) + 1,
            "text": text}
    else:
        assert proof["hits"] == []


@pytest.mark.parametrize(
    ("track", "names"),
    [
        (Track.CONNECTED_ISV, [
            "04 — Acme Corp — Integration Overview — TPS-1234.md",
            "04a — Acme Corp — PWAF Validation — TPS-1234.json",
            "04b — Acme Corp — Build Report — TPS-1234.md",
            "04c — Acme Corp — User-Agent Proof — TPS-1234.md",
        ]),
        (Track.MCPM, ["mcpm-evidence-overview.md", "mcpm-validate_pwaf.json",
                      "mcpm-build_report.md", "mcpm-user-agent-proof.md"]),
        (Track.BUILT_ON, ["built-on-evidence-overview.md", "built-on-validate_pwaf.json",
                          "built-on-build_report.md", "built-on-user-agent-proof.md"]),
        (Track.DELTA_SHARING, ["delta-sharing-evidence-overview.md",
                               "delta-sharing-validate_pwaf.json",
                               "delta-sharing-build_report.md",
                               "delta-sharing-user-agent-proof.md"]),
    ],
)
def test_each_track_has_its_evidence_pack_template(track: Track, names: list[str]) -> None:
    assert list(evidence_file_names(TEMPLATES[track], partner="Acme Corp",
                                    tps="TPS-1234").values()) == names


def test_connected_isv_names_fall_back_without_a_tps_and_clean_the_partner() -> None:
    names = evidence_file_names(TEMPLATES[Track.CONNECTED_ISV], partner="a/../b\n<x>", tps=None)
    assert list(names.values())[0] == "04 — a..bx — Integration Overview.md"


def _pack(tmp_path: Path, files: dict[str, str]):  # noqa: ANN202
    repo = _Repo(tmp_path, {"README.md": "base\n"})
    bundle, sha = repo.bundle(files)
    tree = repo.tree(bundle, sha, tmp_path / "tree")
    return build_evidence_pack(
        track=Track.CONNECTED_ISV, tree=tree, run_id="run_p1", repo="acme/connector",
        base_sha=repo.base, pr_url="https://github.com/acme/connector/pull/7",
        partner_name=None, tps_ticket="TPS-42",
    )


def test_evidence_pack_holds_the_four_files_and_records_their_hashes(tmp_path: Path) -> None:
    pack = _pack(tmp_path, GOOD_CONNECTOR)
    kinds = [f.kind for f in pack.files]
    assert kinds == ["overview", "validate_pwaf", "build_report", "user_agent"]
    assert pack.files[0].name == "04 — acme — Integration Overview — TPS-42.md"
    overview = pack.files[0].data.decode()
    assert "https://github.com/acme/connector/pull/7" in overview and "PASS" in overview
    pwaf = json.loads(pack.files[1].data)
    assert pwaf["overall"] == "PASS" and pwaf["source"].endswith("@16d7c18")
    assert pack.files[2].data == GOOD_CONNECTOR["build_report.md"].encode()
    data = pack.event_data()
    assert [f["sha256"] for f in data["files"]] == [
        hashlib.sha256(f.data).hexdigest() for f in pack.files
    ]
    assert [base64.b64decode(c) for c in data["contents"]] == [f.data for f in pack.files]
    assert data["pwaf"] == {"overall": "PASS", "summary": pwaf["summary"]}
    assert data["user_agent"]["found"] is True and data["build_report"] == "found"


def test_evidence_pack_without_a_build_report_says_so(tmp_path: Path) -> None:
    files = {k: v for k, v in GOOD_CONNECTOR.items() if k != "build_report.md"}
    # validate_pwaf names this file in its hard-coded-credential detail (repo text in the table).
    files["evil|<b>name`.py"] = 'TOKEN = "' + "dapi" + "0" * 32 + '"\n'
    pack = _pack(tmp_path, files)
    assert [f.kind for f in pack.files] == ["overview", "validate_pwaf", "user_agent"]
    assert pack.event_data()["build_report"] == "missing"
    overview = pack.files[0].data.decode()
    assert "Build report: missing" in overview
    assert "evil\\|&lt;b&gt;name'.py: hardcoded PAT token" in overview
    assert "evil|<b>" not in overview


def _spec(repo: _Repo, bundle: Path, sha: str, work: Path) -> EvidenceSpec:
    return EvidenceSpec(
        origin_bare_path=repo.bare, bundle_path=bundle, expected_bundle_sha256=sha,
        base_sha=repo.base, branch="codaf/7-run", work_dir=work, track=Track.MCPM,
        run_id="run_p1", repo="acme/connector", pr_url=None,
    )


async def test_the_pack_is_built_in_an_isolated_child_that_imports_nothing_planted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import codaf.evidence.runner as runner

    # Make the child's cwd a directory with a planted json.py: without -I, `python -m` would
    # import it from there (sys.path[0] is the cwd).
    planted = tmp_path / "cwd"
    planted.mkdir()
    marker = tmp_path / "planted-ran"
    (planted / "json.py").write_text(f"open({str(marker)!r}, 'w').write('x')\n")
    monkeypatch.setattr(runner.tempfile, "mkdtemp", lambda prefix="": str(planted))
    (tmp_path / "r").mkdir()
    repo = _Repo(tmp_path / "r", {"README.md": "base\n"})
    bundle, sha = repo.bundle(dict(GOOD_CONNECTOR))
    data = await build_evidence_in_subprocess(
        _spec(repo, bundle, sha, tmp_path / "w"), timeout=60
    )
    assert data["pwaf"]["overall"] == "PASS" and data["track"] == "mcpm"
    assert [f["name"] for f in data["files"]][0] == "mcpm-evidence-overview.md"
    assert not marker.exists()
    assert set(child_env()) == {"PATH", "LANG"}


async def test_a_repo_that_stalls_validate_pwaf_is_cut_off(tmp_path: Path) -> None:
    # validate_pwaf's hard-coded-URL lookahead backtracks quadratically on a whitespace run
    # (128 Ki spaces took 45 s): a hostile repo must not stall the worker.
    repo = _Repo(tmp_path, {"README.md": "base\n"})
    slow = 'u = "https://abc.azuredatabricks.net' + " " * 200_000 + 'x"\n'
    bundle, sha = repo.bundle({"c.py": slow})
    with pytest.raises(EvidenceTreeError, match="timed out"):
        await build_evidence_in_subprocess(_spec(repo, bundle, sha, tmp_path / "w"), timeout=2)


def test_a_commit_over_the_caps_fails_closed_instead_of_passing_the_rest(tmp_path: Path) -> None:
    # Pushing a hard-coded token past the file cap must not leave a PASS for the files checked.
    repo = _Repo(tmp_path, dict(GOOD_CONNECTOR))
    bundle, sha = repo.bundle({"zz_hardcoded.py": 'TOKEN = "' + "dapi" + "0" * 32 + '"\n'})
    tree = repo.tree(bundle, sha, tmp_path / "tree", limits=TreeLimits(max_files=4))
    assert tree.incomplete == 1
    pack = build_evidence_pack(track=Track.MCPM, tree=tree, run_id="r", repo="acme/c",
                               base_sha=repo.base, pr_url=None)
    pwaf = json.loads(pack.files[1].data)
    assert pwaf["overall"] == "FAIL" and pack.summary["pwaf"]["overall"] == "FAIL"
    assert pwaf["checks"][-1]["item"] == "evidence-tree-complete"


def test_a_tree_with_too_many_entries_is_refused(tmp_path: Path) -> None:
    repo = _Repo(tmp_path, {f"f{i}.txt": "x" for i in range(6)})
    bundle, sha = repo.bundle({"g.txt": "g"})
    with pytest.raises(EvidenceTreeError, match="more than 5 tree entries"):
        repo.tree(bundle, sha, tmp_path / "tree", limits=TreeLimits(max_entries=5))


def test_a_repo_that_crashes_validate_pwaf_gets_a_fail_not_silence(tmp_path: Path) -> None:
    (tmp_path / "run_tests.sh").mkdir()  # upstream read_text()s it after exists()
    result = run_validate_pwaf(tmp_path)
    assert result["overall"] == "FAIL"
    assert result["checks"] == [{
        "status": "FAIL", "item": "validate-pwaf-error",
        "detail": "validate_pwaf could not check this commit (IsADirectoryError)",
    }]


async def test_a_cancelled_build_kills_its_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    import codaf.evidence.runner as runner

    spawned: list[asyncio.subprocess.Process] = []
    real = asyncio.create_subprocess_exec

    async def _capture(*args: object, **kw: object) -> asyncio.subprocess.Process:
        proc = await real(*args, **kw)  # type: ignore[arg-type]
        spawned.append(proc)
        return proc

    monkeypatch.setattr(runner.asyncio, "create_subprocess_exec", _capture)
    repo = _Repo(tmp_path, {"README.md": "base\n"})
    slow = 'u = "https://abc.azuredatabricks.net' + " " * 400_000 + 'x"\n'
    bundle, sha = repo.bundle({"c.py": slow})
    task = asyncio.create_task(
        build_evidence_in_subprocess(_spec(repo, bundle, sha, tmp_path / "w"), timeout=60)
    )
    await asyncio.sleep(1.5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    [proc] = spawned
    assert proc.returncode is not None  # reaped, not left running
    with pytest.raises(ProcessLookupError):
        os.killpg(proc.pid, 0)  # and no process of its group survives


@pytest.mark.parametrize(
    "name",
    [b"\xffconfig.py", ("d" * 200 + "/") * 6 + "w.py"],
    ids=["undecodable-name", "path-over-1024-bytes"],
)
def test_a_file_hidden_by_its_name_fails_the_pack_closed(tmp_path: Path, name: object) -> None:
    # The skipped file would have failed validate_pwaf on a checkout (hard-coded warehouse id).
    repo = _Repo(tmp_path, dict(GOOD_CONNECTOR))
    body = 'WAREHOUSE = "/sql/1.0/warehouses/0123456789abcdef"\n'
    _git(repo.work, "checkout", "-qB", "codaf/7-run", repo.base)
    path = os.path.join(os.fsencode(repo.work), name) if isinstance(name, bytes) else str(
        repo.work / str(name))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(body)
    _git(repo.work, "add", "-A")
    _git(repo.work, "commit", "-qm", "agent")
    out = tmp_path / "result.bundle"
    _git(repo.work, "bundle", "create", "-q", str(out), f"{repo.base}..codaf/7-run")
    sha = hashlib.sha256(out.read_bytes()).hexdigest()
    tree = repo.tree(out, sha, tmp_path / "tree")
    assert tree.incomplete == 1
    pack = build_evidence_pack(track=Track.MCPM, tree=tree, run_id="r", repo="acme/c",
                               base_sha=repo.base, pr_url=None)
    assert pack.summary["pwaf"]["overall"] == "FAIL"
