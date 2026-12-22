"""TDD (#140): run the real pf-guard script on fixture payloads (python3 -I, JSON on stdin)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from pf_hooks_support import (
    FAKE_TOKEN,
    FakeGateway,
    fake_cli,
    guard_config,
    run_hook,
    write_config,
)


@pytest.fixture
def gateway() -> Iterator[FakeGateway]:
    gw = FakeGateway()
    try:
        yield gw
    finally:
        gw.close()


def _setup(tmp_path: Path, gateway: FakeGateway, **overrides: object) -> tuple[Path, Path, Path]:
    cfg = guard_config(
        tmp_path,
        workspace_host=gateway.url,
        databricks_cli=str(fake_cli(tmp_path)),
        **overrides,
    )
    approved = tmp_path / "approved.json"
    approved.write_text(json.dumps({"attempt_id": "a1", "sha256": []}), encoding="utf-8")
    return write_config(tmp_path, cfg), approved, tmp_path / "run"


def _bash(command: str) -> dict[str, object]:
    return {
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": command},
    }


def test_destructive_command_prints_a_claude_deny_and_records_an_approval_request(
    tmp_path: Path, gateway: FakeGateway
) -> None:
    config, approved, run = _setup(tmp_path, gateway)
    rc, out, _ = run_hook("pf_guard", _bash("databricks jobs delete 7"), config, approved)
    assert rc == 0
    decision = json.loads(out)
    assert decision["hookSpecificOutput"]["hookEventName"] == "PreToolUse"
    assert decision["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "Destructive" in decision["hookSpecificOutput"]["permissionDecisionReason"]
    assert "continueOnBlock" not in decision
    request = json.loads((run / "approval_requests.jsonl").read_text().splitlines()[0])
    assert request["command"] == "databricks jobs delete 7"
    assert request["sha256"] == hashlib.sha256(b"databricks jobs delete 7").hexdigest()
    assert request["approvable"] is True
    assert gateway.requests == []


def test_deny_output_is_a_plain_deny_without_continue_on_block(
    tmp_path: Path, gateway: FakeGateway
) -> None:
    # Verified live (#140): continueOnBlock is ignored by Claude; a plain deny lets the agent go on.
    config, approved, _ = _setup(tmp_path, gateway)
    _, out, _ = run_hook("pf_guard", _bash("databricks apps list"), config, approved)
    assert set(json.loads(out)) == {"hookSpecificOutput"}


def test_judge_allow_prints_nothing_and_sends_bearer_token(
    tmp_path: Path, gateway: FakeGateway
) -> None:
    config, approved, run = _setup(tmp_path, gateway)
    rc, out, err = run_hook("pf_guard", _bash("git status"), config, approved)
    assert (rc, out) == (0, "")
    path, headers, body = gateway.requests[0]
    assert path == "/ai-gateway/anthropic/v1/messages"
    assert headers["Authorization"] == f"Bearer {FAKE_TOKEN}"
    assert body["model"] == "system.ai.claude-haiku-5-5"
    # #250: with thinking on, Haiku spent the token budget thinking and cut the verdict off.
    assert body["thinking"] == {"type": "disabled"}
    assert "git status" in json.dumps(body["messages"])
    assert "/Workspace/Apps/pf" in body["system"]
    events = (run / "hook_events.jsonl").read_text()
    assert '"layer": "judge"' in events
    for text in (out, err, events):
        assert FAKE_TOKEN not in text


def test_judge_deny_reaches_the_model_as_a_generic_reason(
    tmp_path: Path, gateway: FakeGateway
) -> None:
    gateway.judge_text = 'Verdict: {"decision": "deny", "reason": "script hides a delete"}'
    config, approved, _ = _setup(tmp_path, gateway)
    _, out, _ = run_hook("pf_guard", _bash("python3 t.py"), config, approved)
    reason = json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]
    assert reason.startswith("pf-guard blocked this call")


@pytest.mark.parametrize("reply", ["no json here", '{"decision": "maybe"}'])
def test_unusable_judge_reply_fails_closed(
    tmp_path: Path, gateway: FakeGateway, reply: str
) -> None:
    gateway.judge_text = reply
    config, approved, _ = _setup(tmp_path, gateway)
    _, out, _ = run_hook("pf_guard", _bash("ls"), config, approved)
    assert json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_a_cut_off_judge_reply_fails_closed_and_tells_the_owner_why(
    tmp_path: Path, gateway: FakeGateway
) -> None:
    # #250 live: the verdict ran out of tokens mid-reason, and the record said only "HookError".
    # A cut-off reply is never parsed, even when what arrived reads as a complete allow.
    gateway.judge_text = '{"decision": "allow", "reason": "ok"}'
    gateway.judge_stop_reason = "max_tokens"
    config, approved, run = _setup(tmp_path, gateway)
    _, out, _ = run_hook("pf_guard", _bash("python3 t.py"), config, approved)
    reason = json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]
    assert reason.startswith("pf-guard judge unavailable (HookError)")
    request = json.loads((run / "approval_requests.jsonl").read_text().splitlines()[0])
    assert request["layer"] == "judge_unavailable"
    assert "max_tokens" in request["detail"]
    assert "max_tokens" not in out


def test_token_helper_failure_fails_closed(tmp_path: Path, gateway: FakeGateway) -> None:
    config, approved, _ = _setup(tmp_path, gateway)
    cfg = json.loads(config.read_text())
    cfg["databricks_cli"] = str(fake_cli(tmp_path / "..", exit_code=1))
    config.write_text(json.dumps(cfg))
    _, out, _ = run_hook("pf_guard", _bash("ls"), config, approved)
    assert "judge unavailable" in json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]
    assert gateway.requests == []


@pytest.mark.parametrize("stdin", ["", "not json", "[1, 2]"])
def test_malformed_stdin_fails_closed(tmp_path: Path, gateway: FakeGateway, stdin: str) -> None:
    config, approved, _ = _setup(tmp_path, gateway)
    _, out, _ = run_hook("pf_guard", stdin, config, approved)
    assert json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_missing_config_fails_closed(tmp_path: Path) -> None:
    _, out, _ = run_hook("pf_guard", _bash("ls"), tmp_path / "nope.json", tmp_path / "nope2")
    assert json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_approved_hash_for_another_attempt_is_ignored(
    tmp_path: Path, gateway: FakeGateway
) -> None:
    config, approved, _ = _setup(tmp_path, gateway)
    command = "databricks jobs delete 7"
    digest = hashlib.sha256(command.encode()).hexdigest()
    approved.write_text(json.dumps({"attempt_id": "other", "sha256": [digest]}))
    _, out, _ = run_hook("pf_guard", _bash(command), config, approved)
    assert json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny"
    approved.write_text(json.dumps({"attempt_id": "a1", "sha256": [digest]}))
    _, out, _ = run_hook("pf_guard", _bash(command), config, approved)
    assert out == ""


def test_read_only_tool_needs_no_network(tmp_path: Path, gateway: FakeGateway) -> None:
    config, approved, _ = _setup(tmp_path, gateway)
    payload = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Read",
        "tool_input": {"file_path": "/x"},
    }
    assert run_hook("pf_guard", payload, config, approved)[1] == ""
    assert gateway.requests == []


def test_a_cli_the_agent_could_replace_is_never_used(tmp_path: Path, gateway: FakeGateway) -> None:
    config, approved, _ = _setup(tmp_path, gateway)
    cfg = json.loads(config.read_text())
    cfg["databricks_cli_trust_any_owner"] = False  # production: root-owned candidates only
    config.write_text(json.dumps(cfg))
    _, out, _ = run_hook("pf_guard", _bash("ls"), config, approved)
    assert "judge unavailable" in json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]
    assert gateway.requests == []


def test_codex_nested_shell_is_caught_by_the_hook(tmp_path: Path, gateway: FakeGateway) -> None:
    # Verified live (#140): Codex execpolicy misses `bash -lc '…'` nested inside a command, and
    # Codex hands the hook the inner command string.
    config, approved, _ = _setup(tmp_path, gateway)
    nested = _bash("bash -lc 'databricks secrets list-scopes'")
    _, out, _ = run_hook("pf_guard", nested, config, approved)
    assert json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_otel_headers_helper_prints_one_bearer_header(tmp_path: Path, gateway: FakeGateway) -> None:
    config, approved, _ = _setup(tmp_path, gateway)
    rc, out, err = run_hook("pf_otel_headers", "", config, approved)
    assert rc == 0
    assert json.loads(out) == {"Authorization": f"Bearer {FAKE_TOKEN}"}
    assert FAKE_TOKEN not in err


def test_otel_headers_helper_fails_without_a_trusted_cli(tmp_path: Path) -> None:
    config = write_config(tmp_path, guard_config(tmp_path, databricks_cli_trust_any_owner=False,
                                                 databricks_cli=str(fake_cli(tmp_path))))
    rc, out, _ = run_hook("pf_otel_headers", "", config, tmp_path / "x")
    assert rc == 1
    assert out == ""


def test_hook_deadline_denies_before_the_hook_timeout(
    tmp_path: Path, gateway: FakeGateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    import io
    import time

    from pf_hooks_support import load_hook

    guard = load_hook("pf_guard")
    monkeypatch.setattr(guard, "HOOK_DEADLINE_SECONDS", 1)
    config, approved, _ = _setup(tmp_path, gateway)

    def slow_judge(tool: str, subject: str) -> tuple[bool, str]:
        time.sleep(5)
        return True, ""

    out = io.StringIO()
    started = time.monotonic()
    guard.run(io.StringIO(json.dumps(_bash("ls"))), out, config_path=str(config),
              approved_path=str(approved), judge=slow_judge)
    assert time.monotonic() - started < 4
    assert json.loads(out.getvalue())["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_judge_reason_reaches_the_agent_and_the_approval_record(
    tmp_path: Path, gateway: FakeGateway
) -> None:
    # #335 (owner): a verdict tells the agent its one-line reason (it used to be hidden).
    gateway.judge_text = '{"decision": "deny", "reason": "THE-RATIONALE"}'
    config, approved, run = _setup(tmp_path, gateway)
    _, out, _ = run_hook("pf_guard", _bash("python3 t.py"), config, approved)
    assert "THE-RATIONALE" in json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]
    assert "THE-RATIONALE" in (run / "approval_requests.jsonl").read_text()
    body = gateway.requests[0][2]
    assert json.loads(body["messages"][0]["content"].split("\n", 1)[1]) == {
        "tool": "Bash",
        "call": "python3 t.py",
    }


def test_a_lone_surrogate_still_gets_a_deny_never_a_crash(
    tmp_path: Path, gateway: FakeGateway
) -> None:
    # #191 review: a crash after the decision (the request log hashed strict UTF-8) exited 1 with
    # no output, and a failed hook lets the call through.
    config, approved, _ = _setup(tmp_path, gateway)
    payload = '{"tool_name":"Bash","tool_input":{"command":"\\ud800 ; databricks apps delete pf"}}'
    rc, out, _ = run_hook("pf_guard", payload, config, approved)
    assert rc == 0
    assert json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny"
