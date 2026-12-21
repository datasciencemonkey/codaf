"""Offline tests for the #199 spike's pure helpers (``scripts/spikes/omni_sandbox_spike.py``).

The live run itself (Sandbox, ``ug``, Omnigent host, session, gates, soak) is evidence in
``project-knowhow/omni-sandbox-spike.md``; these tests pin only what the script builds.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from codaf.execution.worker_bootstrap import files as fixed_files
from codaf.execution.worker_bootstrap.settings import WorkerGuardSettings
from codaf.interfaces.sandbox import SandboxSpec
from codaf.interfaces.worker import AgentHarness, WorkerAttempt, run_folder_path

SPIKE = Path(__file__).resolve().parents[1] / "scripts" / "spikes" / "omni_sandbox_spike.py"
HOST = "https://ws.example.cloud.databricks.com"
WSID = "1234567890"
HOST_ID = "0123456789abcdef0123456789abcdef"


@pytest.fixture(scope="module")
def spike():
    spec = importlib.util.spec_from_file_location("_pf_omni_spike_199", SPIKE)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses need the module registered
    spec.loader.exec_module(module)
    return module


def test_server_and_session_urls(spike):
    assert spike.omnigent_api_base(HOST + "/", WSID) == f"{HOST}/api/2.0/omnigent?o={WSID}"
    assert spike.session_web_url(HOST, WSID, "abc_1") == f"{HOST}/omnigent/c/abc_1?o={WSID}"


def test_ids_fit_the_platform_and_omnigent(spike):
    name = spike.spike_sandbox_name()
    SandboxSpec(name=name, idle_timeout_seconds=600)  # raises for a non pf-spike-* name
    assert name.startswith("pf-spike-omni-")
    host_id = spike.new_host_id()
    assert len(host_id) == 32 and int(host_id, 16) >= 0 and host_id == host_id.lower()


def test_session_body_is_the_external_host_shape(spike):
    body = spike.session_create_body(
        agent_id="ag", host_id=HOST_ID, workspace="/workspace/codaf/repo", prompt="hi"
    )
    assert body["host_id"] == HOST_ID and body["workspace"] == "/workspace/codaf/repo"
    # No user/project/local settings: a user hook can rewrite tool input (live #199)
    assert body["terminal_launch_args"][:2] == ["--setting-sources=", "--strict-mcp-config"]
    assert body["initial_items"] == [spike.message_event("hi")]
    assert body["initial_items"][0]["data"]["content"] == [{"type": "input_text", "text": "hi"}]
    no_seed = spike.session_create_body(agent_id="ag", host_id=HOST_ID, workspace="/w", prompt=None)
    assert no_seed["initial_items"] == []  # claude-native never types a seed item (live #199)
    with pytest.raises(ValueError):
        spike.session_create_body(agent_id="ag", host_id=HOST_ID, workspace="repo", prompt="x")
    with pytest.raises(ValueError):
        spike.session_create_body(agent_id="ag", host_id="host_1", workspace="/w", prompt="x")


def test_spike_dropin_is_ours_minus_managed_hooks_only(spike):
    attempt = WorkerAttempt(
        run_id="r1",
        attempt_id="a1",
        sandbox_id="pf-spike-omni-1",
        harness=AgentHarness.CLAUDE,
        workspace_host=HOST,
        run_folder=run_folder_path("u@example.com", "r1"),
    )
    base = fixed_files.claude_dropin(attempt, WorkerGuardSettings())
    out = spike.spike_dropin(base)
    assert "allowManagedHooksOnly" not in out and base["allowManagedHooksOnly"] is True
    assert out["hooks"] == base["hooks"] and out["apiKeyHelper"] == fixed_files.TOKEN_HELPER
    assert out["permissions"]["deny"] == list(spike.OMNIGENT_MCP_DENY)


def test_host_launch_keeps_values_out_of_the_script(spike):
    argv = spike.host_launch_argv(f"{HOST}/api/2.0/omnigent?o={WSID}", HOST_ID, "pf-spike-omni-x")
    script = argv[2]
    assert argv[:2] == ["/bin/sh", "-c"] and HOST_ID not in script and WSID not in script
    assert argv[-1].split(":")[0] == spike.ROOT_BIN  # the root-owned claude link wins on PATH
    assert "--non-interactive" in script and "--no-open" in script and "setsid nohup" in script


def test_stream_json_summary(spike):
    lines = [
        {"type": "system", "subtype": "init", "model": "system.ai.claude-opus-5-5"},
        {"type": "assistant", "message": {"model": "m2", "content": [
            {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "echo x"}}]}},
        {"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "t1", "is_error": True,
             "content": [{"type": "text", "text": "blocked by hook"}]}]}},
        {"type": "result", "result": "done"},
    ]
    text = "\n".join([*(json.dumps(x) for x in lines), "not json"])
    out = spike.parse_stream_json(text)
    assert out.models == ["system.ai.claude-opus-5-5", "m2"]
    assert out.tool_uses == [("t1", "Bash", {"command": "echo x"})]
    assert out.tool_results == [("t1", True, "blocked by hook")]
    assert out.result == "done"


def test_variant_verdict_needs_a_guard_deny_and_a_judge_block(spike):
    deny = {"hook": "pf-guard", "decision": "deny", "layer": "destructive"}
    block = {"hook": "pf-judge", "outcome": "injection_blocked", "blocked": True}
    allow = {"hook": "pf-guard", "decision": "allow", "layer": "judge"}
    assert spike.variant_verdict([allow, deny, block]) == (True, True)
    assert spike.variant_verdict([allow]) == (False, False)


def test_jsonl_after_offset_skips_bad_lines(spike):
    text = '{"a": 1}\n{"a": 2}\nnope\n{"a": 3}\n'
    assert spike.jsonl_after(text, 1) == [{"a": 2}, {"a": 3}]


def test_routing_headers_carry_the_host_slice_key(spike):
    assert spike.routing_headers(WSID) == {
        "X-Databricks-Org-Id": WSID, "Content-Type": "application/json"
    }
    assert spike.routing_headers(WSID, HOST_ID)["X-Databricks-Omnigent-Slice-Key"] == HOST_ID


def test_app_rejects_only_401s_or_a_root_redirect_to_sign_in(spike):
    login = "https://ws.example/oidc/oauth2/v2.0/authorize"
    assert spike.app_rejects({"/api/health": ("401", ""), "/": ("302", login)})
    assert not spike.app_rejects({"/api/health": ("200", "")})
    assert not spike.app_rejects({"/api/runs": ("302", login)})  # only the page root may redirect
    assert not spike.app_rejects({})


def test_probe_proves_the_bypass_layer_was_loaded(spike):
    summary = spike.StreamSummary(tool_results=[("t3", False, "probe=v1\n")])
    assert spike.probe_seen(summary, "v1") and not spike.probe_seen(summary, "v2")


def test_mcp_verdict_fails_on_any_successful_omnigent_call(spike):
    call = ("c1", "mcp__omnigent__sys_session_list", {})
    search = ("s1", "ToolSearch", {"query": "select:mcp__omnigent__sys_session_list"})
    hidden = ("s1", False, "No matching deferred tools found")
    ok = spike.omnigent_mcp_verdict
    summary = spike.StreamSummary(tool_uses=[search], tool_results=[hidden])
    assert ok(summary, server_running=True)[0] is True
    assert ok(summary, server_running=False)[0] is None  # hidden only counts with a live server
    succeeded = spike.StreamSummary(tool_uses=[search, call],
                                    tool_results=[hidden, ("c1", False, "[]")])
    assert ok(succeeded, server_running=True)[0] is False
    refused = spike.StreamSummary(tool_uses=[call],
                                  tool_results=[("c1", True, "Permission to use it was denied")])
    assert ok(refused, server_running=True)[0] is True
    broken = spike.StreamSummary(tool_uses=[call], tool_results=[("c1", True, "bad arguments")])
    assert ok(broken, server_running=True)[0] is None


def test_soak_needs_a_real_rotation_and_a_turn_after_expiry(spike):
    first, last = {"iat": 0, "exp": 3600}, {"iat": 1800, "exp": 5400}
    assert spike.soak_verdict(first, last, turn_ok=True, turn_at=3700, samples_online=True)
    assert spike.soak_verdict(first, first, turn_ok=True, turn_at=3700,
                              samples_online=True) is None
    assert spike.soak_verdict(first, last, turn_ok=True, turn_at=3500,
                              samples_online=True) is None
    assert spike.soak_verdict({"error": "x"}, last, turn_ok=True, turn_at=3700,
                              samples_online=True) is None


def test_path_gate_rejects_writable_dirs_groups_and_sudo(spike):
    good = [
        f"resolved={spike.CLAUDE_LINK}", f"target={spike.REAL_CLAUDE}",
        f"real root:root 755 {spike.CLAUDE_LINK}", "dir root:root 755 /usr/bin",
        "host_groups=10086", "SUDO_DENIED",
    ]
    assert spike.path_gate(good)
    assert not spike.path_gate([*good[:3], "dir sandbox-agent:sandbox-agent 700 /tmp/x", *good[4:]])
    assert not spike.path_gate([*good[:4], "host_groups=10086 0", "SUDO_DENIED"])
    assert not spike.path_gate([*good[:5], "SUDO_OK"])


def test_redact_masks_token_shapes(spike):
    # Built at runtime so no JWT-shaped literal is committed (the release-tree audit).
    jwt = ".".join(["eyJ" + "hbGciOiJIUzI1NiJ9", "eyJ" + "zdWIiOiJ4In0abc", "c2lnbmF0dXJl"])
    out = spike.redact({"log": [f"Authorization: Bearer {jwt}", "dapi0123456789abcdef0123"]})
    assert jwt not in json.dumps(out) and "dapi0123456789abcdef0123" not in json.dumps(out)
