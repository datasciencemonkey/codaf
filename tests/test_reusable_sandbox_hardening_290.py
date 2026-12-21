"""TDD (#290): a reusable Sandbox is hardened once, then checked before every run in it.

``harden`` runs the same root bootstrap as a run Sandbox, once, for the Sandbox's own shared
attempt. A run in it never runs anything as root: ``check_reused`` and ``prepare_reused`` check
that hardening, end what an earlier run left running, clear what a later process would load on
its own, and do the run's own (sandbox-agent) steps. The hooks log into each run's own folder.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import pytest
from tests.fake_sandbox import ExecCall
from tests.test_worker_bootstrap_preparer_140 import SimImage, _fields, _preparer, _setup

from codaf.execution.worker_bootstrap.settings import WorkerGuardSettings
from codaf.interfaces.sandbox import ExecResult
from codaf.interfaces.worker import (
    ApprovedCommand,
    HardeningFailedError,
    PreparedWorker,
    WorkerAttempt,
    run_folder_path,
)
from pf_hooks_support import load_hook

OWNER = "owner@example.com"


@dataclass
class ReuseImage(SimImage):
    setuid: bool = False
    resets: list[str] = field(default_factory=list)

    def __call__(self, call: ExecCall) -> ExecResult | None:
        if "pf-reset" in call.argv:
            self.resets.append(call.argv[-1])
            failing = self.setuid and call.argv[-1] == "start"
            return ExecResult(0, "PF_FAIL setuid file\n" if failing else "PF_OK\n", "")
        return super().__call__(call)


def _shared(run: WorkerAttempt) -> WorkerAttempt:
    return WorkerAttempt(**{
        **_fields(run), "run_id": "box-0a1b2c3d4e", "attempt_id": "att-box1",
        "run_folder": run_folder_path(OWNER, "box-0a1b2c3d4e"), "shared_sandbox": True,
    })


async def _hardened(**sim: object):  # type: ignore[no-untyped-def]
    client, image, run = await _setup()
    image = ReuseImage(client=client, sandbox_id=run.sandbox_id, **sim)  # type: ignore[arg-type]
    client._handlers = [image]
    prep = _preparer()
    hardening = await prep.harden(client, _shared(run))
    return client, image, run, prep, hardening


def test_hooks_in_a_shared_sandbox_log_into_the_runs_own_folder_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    common = load_hook("pf_common")
    box = run_folder_path(OWNER, "box-0a1b2c3d4e")
    mine = run_folder_path(OWNER, "run_two")
    monkeypatch.setenv("CODAF_RUN_FOLDER", mine)
    assert common.log_folder({"run_folder": box, "shared_sandbox": True}) == mine
    assert common.log_folder({"run_folder": box}) == box  # a run Sandbox: its own folder only
    monkeypatch.setenv("CODAF_RUN_FOLDER", "/home/sandbox-agent/.bashrc.d/x")
    assert common.log_folder({"run_folder": box, "shared_sandbox": True}) == box
    # An Omnigent session's hooks do not get the wrapper's env (live): the work dir names the run
    monkeypatch.delenv("CODAF_RUN_FOLDER")
    cfg = {"run_folder": box, "shared_sandbox": True, "user_home": "/home/sandbox-agent"}
    assert common.log_folder(cfg, "/home/sandbox-agent/.partyfact/run_two/repo/src") == mine
    assert common.log_folder(cfg, "/home/sandbox-agent/.partyfact/../.bashrc") == box


async def test_a_run_in_a_hardened_reusable_sandbox_prepares_without_root() -> None:
    client, image, run, prep, hardening = await _hardened()
    guard = json.loads(image.installed["/opt/partyfact/guard.json"][1])
    assert guard["shared_sandbox"] is True and guard["attempt_id"] == "att-box1"
    assert hardening.attempt_id == "att-box1" and len(hardening.manifest_sha256) == 64
    assert image.skills == {}  # the skills are each run's, not the Sandbox's

    client.exec_calls.clear()
    assert await prep.check_reused(client, run, hardening) == "intact"
    worker = await prep.prepare_reused(client, run, hardening)
    assert isinstance(worker, PreparedWorker) and worker.attempt == run
    tags = [next((a for a in c.argv if a.startswith("pf-")), "") for c in client.exec_calls]
    assert "pf-install" not in tags and "pf-start" not in tags  # nothing runs as root
    assert image.resets == ["start"]
    assert tags.index("pf-probe") < tags.index("pf-reset") < tags.index("pf-skills")
    assert image.skills and ".claude/settings.json" in image.user_files


@pytest.mark.parametrize("case", ["missing", "drifted", "tampered"])
async def test_check_reused_tells_a_restart_and_a_version_change_from_tampering(
    case: str,
) -> None:
    client, image, run, prep, hardening = await _hardened()
    if case == "missing":  # a restart: only the home is kept, the image's sudo is back
        image.installed.clear()
        image.drop_privilege = False
        assert await prep.check_reused(client, run, hardening) == "missing"
    elif case == "drifted":  # PartyFact now installs something else; sudo is still gone
        prep.settings = WorkerGuardSettings(judge_model="system.ai.another-judge")
        assert await prep.check_reused(client, run, hardening) == "drifted"
    else:
        image.tamper = "content:/opt/partyfact/guard.json"
        with pytest.raises(HardeningFailedError, match="missing or were changed"):
            await prep.check_reused(client, run, hardening)
        with pytest.raises(HardeningFailedError):
            await prep.prepare_reused(client, run, hardening)


async def test_prepare_reused_refuses_a_setuid_leftover_and_approved_commands() -> None:
    client, _image, run, prep, hardening = await _hardened(setuid=True)
    with pytest.raises(HardeningFailedError, match="setuid"):
        await prep.prepare_reused(client, run, hardening)
    approved = WorkerAttempt(**{
        **_fields(run), "approved_commands": (ApprovedCommand(tool="Bash", command="make"),),
    })
    with pytest.raises(HardeningFailedError, match="new Sandbox"):
        await prep.prepare_reused(client, approved, hardening)
