"""TDD (#140): the root bootstrap script (spec §9.0): fixed files only, then drop privilege."""

from __future__ import annotations

import base64
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from codaf.execution.worker_bootstrap import files, script
from codaf.execution.worker_bootstrap.settings import WorkerGuardSettings
from codaf.interfaces.worker import (
    BOOTSTRAP_SENTINEL_PATH,
    AgentHarness,
    WorkerAttempt,
    run_folder_path,
)

BASH = shutil.which("bash") or "/bin/bash"


def _attempt(attempt_id: str = "a1", run_id: str = "r1") -> WorkerAttempt:
    return WorkerAttempt(
        run_id=run_id,
        attempt_id=attempt_id,
        sandbox_id="sbx-1",
        harness=AgentHarness.CLAUDE,
        workspace_host="https://example.cloud.databricks.com",
        run_folder=run_folder_path("owner@example.com", run_id),
    )


def _plan(attempt: WorkerAttempt | None = None) -> script.BootstrapPlan:
    attempt = attempt or _attempt()
    return script.BootstrapPlan(
        attempt_id=attempt.attempt_id,
        files=files.render_fixed_files(attempt, WorkerGuardSettings(), "w1"),
    )


def test_script_is_valid_bash() -> None:
    proc = subprocess.run(  # noqa: S603
        [BASH, "-n"], input=script.render_bootstrap_script(_plan()), text=True, check=False
    )
    assert proc.returncode == 0


def test_every_payload_decodes_to_the_rendered_file() -> None:
    plan = _plan()
    text = script.render_bootstrap_script(plan)
    found = dict(
        (m.group(1), (int(m.group(2), 8), base64.b64decode(m.group(3))))
        for m in re.finditer(r"^pf_file '([^']+)' (0[0-7]{3}) '([A-Za-z0-9+/=]*)'$", text, re.M)
    )
    for item in plan.files:
        assert found[item.path] == (item.mode, item.content)
    assert found[BOOTSTRAP_SENTINEL_PATH] == (0o644, b"a1")


def test_privilege_removal_comes_after_the_files_and_the_sentinel_comes_last() -> None:
    text = script.render_bootstrap_script(_plan())
    last_file = max(text.index(f"pf_file '{f.path}'") for f in _plan().files)
    gpasswd_root = text.index("for g in root docker")
    sudoers = text.index("rm -f '/etc/sudoers.d/sandbox-agent'")
    sentinel = text.index(f"pf_file '{BOOTSTRAP_SENTINEL_PATH}'")
    assert last_file < gpasswd_root < sudoers < sentinel
    assert text.rstrip().endswith(f"pf_file '{BOOTSTRAP_SENTINEL_PATH}' 0644 'YTE='")


def test_only_the_attempt_id_and_base64_payloads_vary_between_attempts() -> None:
    def skeleton(text: str) -> str:
        return re.sub(r"'[A-Za-z0-9+/=]{4,}'$", "'<b64>'", text, flags=re.M)

    one = script.render_bootstrap_script(_plan(_attempt("a1", "r1")))
    two = script.render_bootstrap_script(_plan(_attempt("zz-9", "other-run")))
    assert skeleton(one).replace("a1", "<id>") == skeleton(two).replace("zz-9", "<id>")
    assert "other-run" not in two  # run-plan identifiers only appear inside base64 data


def test_rejects_paths_outside_partyfact_locations() -> None:
    evil = files.InstalledFile("/etc/sudoers.d/evil", b"x", 0o644)
    with pytest.raises(ValueError):
        script.BootstrapPlan(attempt_id="a1", files=(evil,))
    with pytest.raises(ValueError):
        script.BootstrapPlan(attempt_id="a1'; rm -rf /", files=())
    with pytest.raises(ValueError):
        script.BootstrapPlan(
            attempt_id="a1", files=(files.InstalledFile("/opt/partyfact/x", b"", 0o4755),)
        )


# --- execute it for real under a path prefix with stubbed privileged tools ------------------


def _stub_bin(tmp_path: Path, groups: str = "sandbox-agent root docker") -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"
    stubs = {
        "id": f'#!/bin/sh\nif [ "$1" = "-u" ]; then echo 0; else echo "{groups}"; fi\n',
        "chown": f'#!/bin/sh\necho "chown $*" >> "{log}"\n',
        "gpasswd": f'#!/bin/sh\necho "gpasswd $*" >> "{log}"\n',
        # Drops -o/-g (the test user cannot chown) and records the call.
        "install": (
            f'#!/bin/bash\necho "install $*" >> "{log}"\nargs=()\n'
            'while [ $# -gt 0 ]; do case "$1" in -o|-g) shift 2;; *) args+=("$1"); shift;; esac; '
            'done\nexec /usr/bin/install "${args[@]}"\n'
        ),
    }
    for name, body in stubs.items():
        (bin_dir / name).write_text(body)
        (bin_dir / name).chmod(0o755)
    return bin_dir


def _run(tmp_path: Path, text: str) -> subprocess.CompletedProcess[str]:
    """As the Sandbox runs it: a file (``bash <path>``); the script is over one argv's 128 KiB."""
    path_env = f"{tmp_path / 'bin'}:/usr/bin:/bin"
    path = tmp_path / "pf-bootstrap.sh"
    path.write_text(text, encoding="utf-8")
    return subprocess.run(  # noqa: S603
        [BASH, str(path)], env={"PATH": path_env}, capture_output=True, text=True, check=False
    )


def test_bootstrap_installs_files_drops_privilege_and_writes_the_sentinel(tmp_path: Path) -> None:
    _stub_bin(tmp_path)
    root = tmp_path / "root"
    (root / "etc/sudoers.d").mkdir(parents=True)
    (root / "etc/sudoers.d/sandbox-agent").write_text("sandbox-agent ALL=(ALL) NOPASSWD:ALL\n")
    plan = _plan()
    text = script.render_bootstrap_script(
        plan, prefix=str(root), path_env=f"{tmp_path / 'bin'}:/usr/bin:/bin"
    )
    proc = _run(tmp_path, text)
    assert proc.returncode == 0, proc.stderr
    for item in plan.files:
        installed = root / item.path.lstrip("/")
        assert installed.read_bytes() == item.content
        assert installed.stat().st_mode & 0o7777 == item.mode
    assert (root / BOOTSTRAP_SENTINEL_PATH.lstrip("/")).read_text() == "a1"
    assert not (root / "etc/sudoers.d/sandbox-agent").exists()
    calls = (tmp_path / "calls.log").read_text()
    assert "gpasswd -d sandbox-agent root" in calls
    assert "gpasswd -d sandbox-agent docker" in calls
    assert "gpasswd -d sandbox-agent sudo" not in calls  # not a member in this stub
    assert "chown root:root" in calls
    assert f"install -d -o sandbox-agent -g sandbox-agent -m 0755 {root}/workspace/codaf" in calls
    text_again = script.render_bootstrap_script(plan, prefix=str(root))
    assert f"[ -e '{root}/workspace' ] || install -d" in text_again
    assert (root / "workspace/codaf").is_dir()
    assert calls.index("workspace/codaf") < calls.index("gpasswd -d sandbox-agent root")
    assert not (root / "opt/partyfact/bootstrap.failed").exists()
    leftovers = [p for p in root.rglob(".pf-*")]
    assert leftovers == []


def test_bootstrap_failure_writes_the_failed_marker_and_no_sentinel(tmp_path: Path) -> None:
    _stub_bin(tmp_path)
    root = tmp_path / "root"
    root.mkdir()
    (root / "etc").mkdir()
    (root / "etc/codex").write_text("a file where a directory must go")
    text = script.render_bootstrap_script(
        _plan(), prefix=str(root), path_env=f"{tmp_path / 'bin'}:/usr/bin:/bin"
    )
    proc = _run(tmp_path, text)
    assert proc.returncode != 0
    assert (root / "opt/partyfact/bootstrap.failed").exists()
    assert not (root / BOOTSTRAP_SENTINEL_PATH.lstrip("/")).exists()


def test_bootstrap_refuses_to_run_as_non_root(tmp_path: Path) -> None:
    bin_dir = _stub_bin(tmp_path)
    (bin_dir / "id").write_text("#!/bin/sh\necho 1000\n")
    root = tmp_path / "root"
    root.mkdir()
    text = script.render_bootstrap_script(
        _plan(), prefix=str(root), path_env=f"{bin_dir}:/usr/bin:/bin"
    )
    assert _run(tmp_path, text).returncode != 0
    assert not (root / BOOTSTRAP_SENTINEL_PATH.lstrip("/")).exists()


@pytest.mark.parametrize(
    ("uv_stat", "uv_rc", "uv_runs"),
    [
        ("0:regular file:-r-xr-xr-x", 0, True),
        ("0:regular file:-r-xr-xr-x", 1, True),  # a failed install never fails the bootstrap
        ("10086:regular file:-rwxr-xr-x", 0, False),  # a uv root does not own never runs
        ("0:regular file:-rwxrwxr-x", 0, False),  # nor one its group can write
    ],
)
def test_bootstrap_installs_the_pinned_test_toolchain_best_effort(
    tmp_path: Path, uv_stat: str, uv_rc: int, uv_runs: bool
) -> None:
    # #250: workers had no pytest. Root installs the hash-pinned wheels with the image's uv
    # before the privilege drop, so the agent can run pytest but never change it.
    bin_dir = _stub_bin(tmp_path)
    log = tmp_path / "calls.log"
    (bin_dir / "stat").write_text(f'#!/bin/sh\necho "{uv_stat}"\n')
    (bin_dir / "stat").chmod(0o755)
    root = tmp_path / "root"
    uv = root / "usr/local/bin/uv"
    uv.parent.mkdir(parents=True)
    uv.write_text(f'#!/bin/sh\necho "uv $*" >> "{log}"\nexit {uv_rc}\n')
    uv.chmod(0o755)
    text = script.render_bootstrap_script(
        _plan(), prefix=str(root), path_env=f"{bin_dir}:/usr/bin:/bin"
    )
    proc = _run(tmp_path, text)
    assert proc.returncode == 0, proc.stderr
    assert (root / BOOTSTRAP_SENTINEL_PATH.lstrip("/")).read_text() == "a1"
    assert not (root / "opt/partyfact/bootstrap.failed").exists()
    calls = log.read_text()
    uv_calls = [line for line in calls.splitlines() if line.startswith("uv ")]
    if not uv_runs:
        assert uv_calls == []
        return
    assert len(uv_calls) == 1
    argv = uv_calls[0].split()
    for flag in ("--no-config", "--system", "--require-hashes", "--no-deps"):
        assert flag in argv
    assert argv[argv.index("--only-binary") + 1] == ":all:"
    assert argv[argv.index("-r") + 1] == f"{root}{files.WORKER_TOOLCHAIN_PATH}"
    assert calls.index(uv_calls[0]) < calls.index("gpasswd -d sandbox-agent root")
