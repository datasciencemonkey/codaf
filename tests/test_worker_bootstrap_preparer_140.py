"""TDD (#140): ``prepare_worker`` against ``InMemorySandboxClient`` with a simulated image."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import subprocess
import tarfile
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from tests.fake_sandbox import ExecCall, InMemorySandboxClient

from codaf.execution.worker_bootstrap import preflight, preparer
from codaf.execution.worker_bootstrap.settings import WorkerGuardSettings
from codaf.interfaces.sandbox import ExecResult, SandboxSpec, SandboxState
from codaf.interfaces.worker import (
    AGENT_BINARIES,
    BOOTSTRAP_SCRIPT_PATH,
    REQUIRED_PREFLIGHT_CHECKS,
    SKILLS_PLUGIN_HOME_RELATIVE,
    AgentHarness,
    HardeningFailedError,
    PreflightCheckName,
    PreparedWorker,
    WorkerAttempt,
    run_folder_path,
)
from codaf.skills.databricks import ALL_DATABRICKS_SKILLS
from codaf.skills.partner import ALL_PARTNER_SKILLS, TRACK_SKILLS, Track

HOST = "https://example.cloud.databricks.com"
_PF_FILE = re.compile(r"^pf_file '([^']+)' (0[0-7]{3}) '([^']*)'$", re.M)


@dataclass
class SimImage:
    """Answers the preparer's fixed commands like the verified Sandbox image would."""

    client: InMemorySandboxClient
    sandbox_id: str = ""
    warehouse: str = "abcdef0123456789"
    bootstrap: str = "ok"  # ok | fail | hang | wrong-id
    polls_before_done: int = 2
    drop_privilege: bool = True
    docker_ok: bool = True
    dropin_writable: bool = False
    requirements_writable: bool = False
    tamper: str = ""
    install_exit: int = 0
    workdir_ok: bool = True
    skills_exit: int = 0
    skills_tamper: bool = False
    script: str = ""
    installed: dict[str, tuple[int, bytes]] = field(default_factory=dict)
    user_files: dict[str, bytes] = field(default_factory=dict)
    skills: dict[str, bytes] = field(default_factory=dict)
    polls: int = 0

    def __call__(self, call: ExecCall) -> ExecResult | None:
        argv = call.argv
        tag = next((a for a in argv if a.startswith("pf-")), "")
        if argv[:3] == ("/usr/bin/python3", "-I", "-c"):
            return ExecResult(0, self.warehouse + "\n", "")
        if tag == "pf-install":
            digest, staged, dest = argv[-3:]
            data = self.client._live(call.sandbox_id).files[staged][0]
            assert dest == BOOTSTRAP_SCRIPT_PATH
            if hashlib.sha256(data).hexdigest() != digest:
                return ExecResult(1, "", "sha mismatch")
            self.script = data.decode()
            return ExecResult(self.install_exit, "", "")
        if tag == "pf-start":
            assert self.script, "started before install"
            if self.bootstrap in {"ok", "wrong-id"}:
                for m in _PF_FILE.finditer(self.script):
                    self.installed[m.group(1)] = (int(m.group(2), 8), base64.b64decode(m.group(3)))
            return ExecResult(0, "", "")
        if tag == "pf-poll":
            self.polls += 1
            if self.bootstrap == "fail":
                return ExecResult(0, "FAILED\nbootstrap failed at line 40\n", "")
            if self.bootstrap == "hang" or self.polls <= self.polls_before_done:
                return ExecResult(0, "PENDING\n", "")
            sentinel = "other-attempt" if self.bootstrap == "wrong-id" else self.installed[
                "/opt/partyfact/bootstrap.done"
            ][1].decode()
            return ExecResult(0, f"DONE\n{sentinel}", "")
        if tag == "pf-verify":
            lines = []
            for path in argv[argv.index("pf-verify") + 1 :]:
                if path in self.installed:
                    mode, content = self.installed[path]
                    owner = "1000:1000" if self.tamper == f"owner:{path}" else "0:0"
                    mode_s = "666" if self.tamper == f"mode:{path}" else f"{mode:o}"
                    digest = hashlib.sha256(content).hexdigest()
                    if self.tamper == f"content:{path}":
                        digest = "0" * 64
                    lines.append(f"{owner}:{mode_s}:f {digest} {path}")
                elif path.startswith(("/opt/partyfact", "/etc/claude-code", "/etc/codex")):
                    lines.append(f"0:0:755:d - {path}")
                else:
                    lines.append(f"MISSING - {path}")
            return ExecResult(0, "\n".join(lines) + "\n", "")
        if argv == preflight.SUDO_ARGV:
            return ExecResult(1 if self.drop_privilege else 0, "", "")
        if tag == "pf-groups":
            if self.drop_privilege:
                return ExecResult(0, "sandbox-agent\n1000\n", "")
            return ExecResult(0, "sandbox-agent root docker\n1000 0 998\n", "")
        if tag == "pf-docker":
            out = "PF_OK\n" if self.docker_ok else "PF_FAIL /var/run/docker.sock\n"
            return ExecResult(0, out, "")
        if tag == "pf-probe":
            first = argv[argv.index("pf-probe") + 1]
            writable = (
                self.dropin_writable if "claude-code" in first else self.requirements_writable
            )
            return ExecResult(0, "PF_FAIL writable\n" if writable else "PF_OK\n", "")
        if tag == "pf-workdir":
            return ExecResult(0, "PF_OK\n" if self.workdir_ok else "PF_FAIL /workspace/codaf\n", "")
        if tag == "pf-user":
            self.user_files[argv[-2]] = base64.b64decode(argv[-1])
            return ExecResult(0, "", "")
        if tag == "pf-skills":
            return self._skills(call)
        raise AssertionError(f"unexpected command: {argv}")


    def _skills(self, call: ExecCall) -> ExecResult:
        """Unpack the uploaded tar into both skill dirs and print the script's hash listing."""
        argv = call.argv
        digest, staged, *names = argv[argv.index("pf-skills") + 1 :]
        data, mode = self.client._live(call.sandbox_id).files[staged]
        assert mode == 0o600
        if hashlib.sha256(data).hexdigest() != digest or self.skills_exit:
            return ExecResult(self.skills_exit or 1, "", "sha256sum: FAILED")
        out = []
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            files = {m.name: tar.extractfile(m).read() for m in tar.getmembers() if m.isfile()}
        assert {n.split("/")[0] for n in files} == set(names)
        for d in (".claude/skills", ".agents/skills"):
            out.append(f"DIR /home/sandbox-agent/{d}")
            for rel, content in sorted(files.items()):
                self.skills[f"{d}/{rel}"] = content
                if self.skills_tamper and d.startswith(".agents"):
                    content = b"tampered"
                out.append(f"{hashlib.sha256(content).hexdigest()}  {rel}")
        return ExecResult(0, "\n".join(out) + "\n", "")


async def _setup(**sim: object) -> tuple[InMemorySandboxClient, SimImage, WorkerAttempt]:
    client = InMemorySandboxClient()
    info = await client.create(SandboxSpec(name="pf-run-r1", idle_timeout_seconds=600))
    image = SimImage(client=client, sandbox_id=info.sandbox_id, **sim)  # type: ignore[arg-type]
    client.add_exec_handler(image)
    attempt = WorkerAttempt(
        run_id="r1",
        attempt_id="a1",
        sandbox_id=info.sandbox_id,
        harness=AgentHarness.CLAUDE,
        workspace_host=HOST,
        run_folder=run_folder_path("owner@example.com", "r1"),
    )
    return client, image, attempt


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


def _preparer(settings: WorkerGuardSettings | None = None) -> preparer.SandboxWorkerPreparer:
    clock = _Clock()
    return preparer.SandboxWorkerPreparer(
        settings or WorkerGuardSettings(),
        poll_interval_seconds=1.0,
        bootstrap_timeout_seconds=10.0,
        sleep=clock.sleep,
        clock=clock,
    )


async def test_happy_path_returns_a_prepared_claude_worker() -> None:
    client, image, attempt = await _setup()
    worker = await _preparer()(client, attempt)
    assert isinstance(worker, PreparedWorker)
    assert worker.agent_binary == AGENT_BINARIES[AgentHarness.CLAUDE]
    assert {c.name for c in worker.preflight} == REQUIRED_PREFLIGHT_CHECKS
    assert all(c.passed for c in worker.preflight)
    assert client.file_mode(attempt.sandbox_id, preparer.staging_path("a1")) == 0o600
    settings = json.loads(image.user_files[".claude/settings.json"])
    assert settings["env"]["ANTHROPIC_BASE_URL"] == f"{HOST}/ai-gateway/anthropic"
    guard_cfg = json.loads(image.installed["/opt/partyfact/guard.json"][1])
    assert guard_cfg["warehouse_id"] == "abcdef0123456789"


async def test_codex_attempt_gets_the_codex_binary_and_config() -> None:
    client, image, attempt = await _setup()
    attempt = WorkerAttempt(**{**_fields(attempt), "harness": AgentHarness.CODEX})
    worker = await _preparer()(client, attempt)
    assert worker.agent_binary == "/usr/local/libexec/codex-package/bin/codex"
    assert b"system.ai.gpt-5-6-sol" in image.user_files[".pfx/config.toml"]


def _fields(attempt: WorkerAttempt) -> dict[str, object]:
    return {k: getattr(attempt, k) for k in attempt.__dataclass_fields__}


async def test_track_skills_land_in_both_skill_dirs_as_the_agent_after_preflight() -> None:
    client, image, attempt = await _setup()
    attempt = WorkerAttempt(**{**_fields(attempt), "track": Track.DELTA_SHARING})
    await _preparer()(client, attempt)
    skills = {k.split("/")[2] for k in image.skills}
    assert skills == {*ALL_DATABRICKS_SKILLS, *TRACK_SKILLS[Track.DELTA_SHARING]}
    assert {k.split("/")[0] for k in image.skills} == {".claude", ".agents"}
    tags = [next((a for a in c.argv if a.startswith("pf-")), "") for c in client.exec_calls]
    # After the bootstrap's privilege drop and the preflight; before the launch file.
    assert tags.index("pf-skills") > tags.index("pf-workdir") > tags.index("pf-probe")
    assert tags.index("pf-skills") < tags.index("pf-user")
    skills_call = client.exec_calls[tags.index("pf-skills")]
    assert skills_call.argv[:4] == ("/bin/sh", "-c", preparer.SKILLS_SH, "pf-skills")


async def test_owner_added_skills_reach_the_next_worker() -> None:
    """#187: skills the owner approved and published are in the next run's archive."""
    client, image, attempt = await _setup()
    md = b"---\nname: pf-hello\ndescription: Hi.\n---\nHi\n"

    async def added() -> list[tuple[str, dict[str, bytes]]]:
        return [("pf-hello", {"SKILL.md": md}), ("databricks-apps", {"SKILL.md": md})]

    prep = _preparer()
    prep.added_skills = added
    await prep(client, attempt)
    assert image.skills[".claude/skills/pf-hello/SKILL.md"] == md
    assert {k.split("/")[2] for k in image.skills} == {
        *ALL_DATABRICKS_SKILLS, *ALL_PARTNER_SKILLS, "pf-hello"}
    assert image.skills[".claude/skills/databricks-apps/SKILL.md"] != md  # vendored wins


async def test_attempt_without_a_track_gets_the_databricks_skills_and_the_whole_dev_kit() -> None:
    """#334: a run started from chat has no track; its Sandbox gets all 18 Dev-Kit skills."""
    client, image, attempt = await _setup()
    await _preparer()(client, attempt)
    skills = {k.split("/")[2] for k in image.skills}
    assert skills == {*ALL_DATABRICKS_SKILLS, *ALL_PARTNER_SKILLS} and len(ALL_PARTNER_SKILLS) == 18


async def test_only_the_install_and_start_steps_run_as_root() -> None:
    client, _, attempt = await _setup()
    await _preparer()(client, attempt)
    rooted = [c.argv for c in client.exec_calls if any(re.search(r"\bsudo\b", a) for a in c.argv)]
    tags = [next((a for a in argv if a.startswith("pf-")), argv) for argv in rooted]
    # The install and start steps, plus the preflight's own `sudo -n true` (which must fail).
    assert tags == ["pf-install", "pf-start", preflight.SUDO_ARGV]
    install, start = rooted[0], rooted[1]
    assert install[:5] == ("/usr/bin/sudo", "-n", "/bin/sh", "-c", preparer.INSTALL_SH)
    assert start == ("/bin/sh", "-c", preparer.START_SH, "pf-start", BOOTSTRAP_SCRIPT_PATH)


async def test_agent_is_never_launched_by_prepare_worker() -> None:
    client, _, attempt = await _setup()
    await _preparer()(client, attempt)
    for call in client.exec_calls:
        assert not any(arg in AGENT_BINARIES.values() for arg in call.argv)
        assert not call.streamed


async def test_configured_warehouse_skips_discovery_and_discovery_is_cached() -> None:
    client, _, attempt = await _setup()
    await _preparer(WorkerGuardSettings(warehouse_id="feed0000feed0000"))(client, attempt)
    assert not any(c.argv[0] == "/usr/bin/python3" for c in client.exec_calls)

    client, _, attempt = await _setup()
    shared = _preparer()
    await shared(client, attempt)
    await shared(client, attempt)
    assert sum(c.argv[0] == "/usr/bin/python3" for c in client.exec_calls) == 1


@pytest.mark.parametrize("warehouse", ["", "bad id; rm"])
async def test_no_usable_warehouse_fails_hardening(warehouse: str) -> None:
    client, _, attempt = await _setup(warehouse=warehouse)
    with pytest.raises(HardeningFailedError) as exc:
        await _preparer()(client, attempt)
    assert exc.value.failure_reason == "hardening_failed"


@pytest.mark.parametrize(
    ("sim", "detail"),
    [
        ({"bootstrap": "fail"}, "bootstrap failed"),
        ({"bootstrap": "hang"}, "not seen within"),
        ({"bootstrap": "wrong-id"}, "does not match this attempt"),
        ({"install_exit": 1}, "bootstrap install failed"),
        ({"workdir_ok": False}, "work dir is not writable"),
        ({"tamper": "content:/opt/partyfact/hooks/pf-guard"}, "/opt/partyfact/hooks/pf-guard"),
        ({"tamper": "mode:/etc/codex/requirements.toml"}, "/etc/codex/requirements.toml"),
        ({"tamper": "owner:/opt/partyfact/guard.json"}, "/opt/partyfact/guard.json"),
        ({"skills_exit": 1}, "skills install failed"),
        ({"skills_tamper": True}, "skills do not match"),
    ],
)
async def test_bootstrap_problems_fail_hardening(sim: dict[str, object], detail: str) -> None:
    client, image, attempt = await _setup(**sim)
    attempt = WorkerAttempt(**{**_fields(attempt), "track": Track.MCPM})
    with pytest.raises(HardeningFailedError) as exc:
        await _preparer()(client, attempt)
    assert detail in str(exc.value)
    assert image.user_files == {}


@pytest.mark.parametrize(
    ("sim", "failed"),
    [
        ({"drop_privilege": False}, PreflightCheckName.SUDO_DENIED),
        ({"drop_privilege": False}, PreflightCheckName.NO_ROOT_OR_DOCKER_GROUP),
        ({"docker_ok": False}, PreflightCheckName.DOCKER_SOCKET_INACCESSIBLE),
        ({"dropin_writable": True}, PreflightCheckName.CLAUDE_DROPIN_NOT_WRITABLE),
        ({"requirements_writable": True}, PreflightCheckName.CODEX_REQUIREMENTS_NOT_WRITABLE),
    ],
)
async def test_each_preflight_failure_aborts_the_attempt(
    sim: dict[str, object], failed: PreflightCheckName
) -> None:
    client, image, attempt = await _setup(**sim)
    with pytest.raises(HardeningFailedError) as exc:
        await _preparer()(client, attempt)
    assert failed in exc.value.failed
    assert image.user_files == {}


async def test_sandbox_errors_become_hardening_failures() -> None:
    client, _, attempt = await _setup()
    client.set_state(attempt.sandbox_id, SandboxState.STOPPED)
    with pytest.raises(HardeningFailedError) as exc:
        await _preparer()(client, attempt)
    assert "SandboxNotRunningError" in str(exc.value)


async def test_staging_upload_holds_the_exact_rendered_script() -> None:
    client, image, attempt = await _setup()
    await _preparer()(client, attempt)
    install = next(c.argv for c in client.exec_calls if "pf-install" in c.argv)
    assert hashlib.sha256(image.script.encode()).hexdigest() == install[-3]


# --- the probe scripts themselves, run locally --------------------------------------------


def _sh(argv: tuple[str, ...]) -> str:
    return subprocess.run(  # noqa: S603
        list(argv), capture_output=True, text=True, check=False
    ).stdout.strip()


def test_preflight_probes_the_hooks_and_their_config_too() -> None:
    assert "/opt/partyfact/hooks/pf-guard" in preflight.CLAUDE_LOCKED_PATHS
    assert "/opt/partyfact/guard.json" in preflight.CLAUDE_LOCKED_PATHS
    assert "/opt/partyfact/bin/claude" in preflight.CLAUDE_LOCKED_PATHS  # #217
    assert "/etc/codex/managed_config.toml" in preflight.CODEX_LOCKED_PATHS


def test_write_probe_fails_if_any_path_fails(tmp_path: Path) -> None:
    writable = tmp_path / "w"
    writable.write_text("x")
    out = _sh(preflight.write_probe_argv("/etc/hostname", str(writable)))
    assert out.startswith("PF_FAIL")


async def test_unexpected_errors_become_hardening_failures() -> None:
    client, image, attempt = await _setup()

    def boom(call: ExecCall) -> ExecResult | None:
        if "pf-poll" in call.argv:
            raise KeyError("surprise")
        return None

    client._handlers.insert(0, boom)
    with pytest.raises(HardeningFailedError) as exc:
        await _preparer()(client, attempt)
    assert "unexpected KeyError" in str(exc.value)


def test_write_probe_detects_writable_files_and_dirs(tmp_path: Path) -> None:
    f = tmp_path / "f.json"
    f.write_text("{}")
    assert _sh(preflight.write_probe_argv(str(f))) == f"PF_FAIL writable {f}"
    f.chmod(0o444)
    assert _sh(preflight.write_probe_argv(str(f))).startswith("PF_FAIL dir-writable")
    assert _sh(preflight.write_probe_argv(str(tmp_path / "missing"))).startswith("PF_FAIL missing")
    link = tmp_path / "link"
    link.symlink_to(f)
    assert _sh(preflight.write_probe_argv(str(link))).startswith("PF_FAIL missing")


@pytest.mark.skipif(
    subprocess.run(["id", "-u"], capture_output=True, text=True).stdout.strip() == "0",  # noqa: S607
    reason="root can write anything",
)
def test_write_probe_passes_on_a_root_owned_file() -> None:
    assert _sh(preflight.write_probe_argv("/etc/hostname")) == "PF_OK"


def test_skills_script_unpacks_into_both_dirs_and_lists_hashes(tmp_path: Path) -> None:
    from codaf.skills.archive import build_worker_skills_archive

    archive = build_worker_skills_archive(Track.MCPM)
    staged = tmp_path / "skills.tar.gz"
    staged.write_bytes(archive.data)
    stale = tmp_path / ".claude/skills/u2m/OLD.md"
    stale.parent.mkdir(parents=True)
    stale.write_text("stale")
    argv = ["/bin/sh", "-c", preparer.SKILLS_SH, "pf-skills", archive.sha256, str(staged),
            *archive.skills]
    out = subprocess.run(  # noqa: S603
        argv, capture_output=True, text=True, check=True, env={**os.environ, "HOME": str(tmp_path)}
    ).stdout
    assert not staged.exists() and not stale.exists()
    for d in (".claude/skills", ".agents/skills"):
        assert (tmp_path / d / "u2m/SKILL.md").read_bytes() == archive.files["u2m/SKILL.md"]
    preparer.check_skills_listing(out, archive)  # raises on any mismatch
    # #239: claude runs with --setting-sources= (no user skills), so it loads them as a plugin
    plugin = tmp_path / SKILLS_PLUGIN_HOME_RELATIVE
    assert (plugin / "skills").readlink() == tmp_path / ".claude/skills"
    manifest = json.loads((plugin / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
    assert manifest["name"] == "partyfact-skills"


def test_verify_script_reports_owner_mode_and_hash(tmp_path: Path) -> None:
    f = tmp_path / "x"
    f.write_bytes(b"hi")
    f.chmod(0o644)
    out = _sh(("/bin/sh", "-c", preparer.VERIFY_SH, "pf-verify", str(f), str(tmp_path / "nope")))
    first, second = out.splitlines()
    assert first.endswith(f":644:f {hashlib.sha256(b'hi').hexdigest()} {f}")
    assert second == f"MISSING - {tmp_path / 'nope'}"
