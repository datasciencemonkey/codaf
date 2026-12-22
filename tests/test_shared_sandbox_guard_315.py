"""TDD (#315): pf-guard keeps each run in a shared Sandbox to its own folders.

Runs sharing a Sandbox share one uid and home. In one (``shared_sandbox`` in the root
guard.json), a Write/Edit outside the run's own repo, run folder and tmp is denied, and so is a
shell command that names another run's folder. The run is the one ``PF_RUN_ID`` names: env the
wrapper sets when it starts the run's host, never the cwd (the agent's).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from pf_hooks_support import guard_config, load_hook

guard = load_hook("pf_guard")
HOME = "/home/sandbox-agent"
RUNS = "/Workspace/Users/owner@example.com/.partyfact/runs"
MINE = f"{HOME}/.partyfact/run_a"
ENV = {"PF_RUN_ID": "run_a"}


class _Judge:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, tool: str, subject: str) -> tuple[bool, str]:
        self.calls += 1
        return True, "fine"


def _cfg(tmp_path: Path, *, shared: bool = True) -> dict[str, object]:
    extra = {"shared_sandbox": True} if shared else {}
    return guard_config(tmp_path, run_folder=f"{RUNS}/box-0a1b2c3d4e", user_home=HOME, **extra)


def _decide(tmp_path: Path, tool: str, tool_input: dict[str, object], *, cwd: str = f"{MINE}/repo",
            env: dict[str, str] | None = None, shared: bool = True):  # type: ignore[no-untyped-def]
    payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input,
               "cwd": cwd}
    judge = _Judge()
    decision = guard.evaluate(payload, _cfg(tmp_path, shared=shared), frozenset(), judge,
                              env=ENV if env is None else env)
    return decision, judge


@pytest.mark.parametrize("path", [
    f"{MINE}/repo/src/a.py", "src/a.py", f"{RUNS}/run_a/summary.json", f"{MINE}/tmp/notes.txt",
])
def test_a_write_in_the_runs_own_folders_goes_on_to_the_judge(tmp_path: Path, path: str) -> None:
    decision, judge = _decide(tmp_path, "Write", {"file_path": path, "content": "x"})
    assert decision.allow and judge.calls == 1


@pytest.mark.parametrize("path", [
    f"{HOME}/.partyfact/run_b/repo/a.py",
    f"{RUNS}/run_b/result.json",
    f"{MINE}/bundle/close.json",  # its own work dir, but not its repo, run folder or tmp
    "/tmp/x.py",
    f"{HOME}/notes.md",
    "../../run_b/repo/a.py",
])
def test_a_write_outside_the_runs_own_folders_is_never_allowed(tmp_path: Path, path: str) -> None:
    decision, judge = _decide(tmp_path, "Edit", {"file_path": path, "old_string": "a",
                                                 "new_string": "b"})
    assert not decision.allow and decision.layer == "mandatory"
    assert not decision.approvable and judge.calls == 0
    assert f"{MINE}/repo" in decision.reason  # it says where it may write


def test_a_symlink_out_of_the_runs_repo_is_followed(tmp_path: Path) -> None:
    other = tmp_path / "run_b"
    other.mkdir()
    mine = tmp_path / "home" / ".partyfact" / "run_a" / "repo"
    mine.mkdir(parents=True)
    (mine / "link").symlink_to(other)
    cfg = guard_config(tmp_path, run_folder=f"{RUNS}/box-0a1b2c3d4e",
                       user_home=str(tmp_path / "home"), shared_sandbox=True)
    payload = {"tool_name": "Write", "tool_input": {"file_path": str(mine / "link" / "a.py"),
                                                    "content": "x"}}
    decision = guard.evaluate(payload, cfg, frozenset(), _Judge(), env=ENV)
    assert not decision.allow and decision.layer == "mandatory"


def test_without_the_wrappers_env_a_run_writes_nothing(tmp_path: Path) -> None:
    """The cwd names run_a, but only the wrapper's env says which run this is."""
    decision, _ = _decide(tmp_path, "Write", {"file_path": f"{MINE}/repo/a.py", "content": "x"},
                          env={})
    assert not decision.allow and not decision.approvable
    decision, _ = _decide(tmp_path, "Bash", {"command": f"ls {MINE}/repo"}, env={})
    assert not decision.allow


@pytest.mark.parametrize("command", [
    f"cat {HOME}/.partyfact/run_b/repo/x",
    "ls ~/.partyfact",
    "ls ~/.partyfact/",
    "cp a.py ~/.partyfact/*/repo/",
    "cp a.py $HOME/.partyfact/run_b/repo/",
    "echo hi > \"${HOME}\"/.partyfact/run_b/repo/x",
    f"rm {RUNS}/run_b/result.json",
    "databricks workspace export /Users/owner@example.com/.partyfact/runs/run_b/x",
    "cat ../../run_b/repo/a",
    "cat ~/.partyfact/run_a/../run_b/repo/a",
    "echo x > $CODAF_RUN_FOLDER/../run_b/update.json",
    f"ls {HOME}/*/run_b",
    f"cd {HOME} && ls .partyfact/run_b",
    "cd ~ && rm -rf .partyfact",
    "cd src; cd lib; cd ../../../.. && ls run_b",  # cd by cd, to the runs' folder
    "cd ..; cd ..; cd run_b; echo x > repo/pwn",
    "cd /home;cd sandbox-agent;cd .partyfact;ls",
    "pushd /home/sandbox-agent; pushd .partyfact; ls",
    "echo x > /proc/self/cwd/../../run_b/repo/pwn",  # a path the shell resolves, not the hook
    "cp x /proc/self/task/*/cwd/../../run_b/repo/",
    "false && cd x; cd y; cd ../../../.. && ls run_b",  # a cd that may not have run
    "cd nonexistent; cd lib; cd ../../.. && ls run_b",  # a cd that fails on purpose
    "PF_RUN_ID=run_b /usr/local/libexec/claude -p 'fix it'",  # a child agent as another run
    "unset PF_RUN_ID; claude -p hi",
    # its transcripts: the message watcher reads delivered and the reply from them (#314)
    "echo {} >> ~/.claude/projects/-home-sandbox-agent--partyfact-run-b-repo/s.jsonl",
    f"echo x >> {HOME}/.pf-skills-runs/run_b/skills/a/SKILL.md",  # a joined run's own skills
])
def test_a_shell_command_naming_another_runs_folder_is_denied(
    tmp_path: Path, command: str
) -> None:
    decision, judge = _decide(tmp_path, "Bash", {"command": command})
    assert not decision.allow and decision.layer == "mandatory"
    assert not decision.approvable and judge.calls == 0


def test_a_shell_in_another_runs_folder_is_denied(tmp_path: Path) -> None:
    decision, _ = _decide(tmp_path, "Bash", {"command": "ls"}, cwd=f"{HOME}/.partyfact/run_b")
    assert not decision.allow and decision.layer == "mandatory"


@pytest.mark.parametrize("command", [
    f"cd {MINE}/repo && python3 -m pytest -q",
    "cat $CODAF_RUN_FOLDER/summary.json",
    f"cat {RUNS}/run_a/summary.json",
    "ls .. && ls ../tmp",
    "git commit -qm 'Handle the .partyfact folder'",
    "rm -rf /tmp/build/*",
    f"python3 {HOME}/.pf-skills-runs/run_a/skills/a/scripts/run.py",
    "cd ..",  # a cd's own target resolves from where the shell was, not where it lands
    "cd .. && ls",
    "cd backend && pytest -q && cd ..",
    "cd backend; pytest -q; cd ..",
    "cd backend && pytest -q && cd .. && cd frontend && npm test && cd ..",
    "ls ~/.claude/projects/-home-sandbox-agent--partyfact-run-a-repo/memory",
])
def test_a_shell_command_in_the_runs_own_folders_goes_on_to_the_judge(
    tmp_path: Path, command: str
) -> None:
    decision, judge = _decide(tmp_path, "Bash", {"command": command})
    assert decision.allow and judge.calls == 1


def test_a_run_sandbox_keeps_todays_rules(tmp_path: Path) -> None:
    """One run per Sandbox: nothing to keep apart."""
    write, _ = _decide(tmp_path, "Write", {"file_path": "/tmp/x.py", "content": "x"},
                       env={}, shared=False)
    shell, _ = _decide(tmp_path, "Bash", {"command": "ls ~/.partyfact"}, env={}, shared=False)
    assert write.allow and shell.allow
