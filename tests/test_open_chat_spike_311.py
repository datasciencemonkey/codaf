"""Offline tests for the #311 spike's pure helpers (``scripts/spikes/open_chat_spike.py``).

The live run (two hosts in one Sandbox, idle and busy messages, the soak, the sign-in probes)
is evidence in ``project-knowhow/open-chat-spike.md``; these tests pin only how the script
reads a status timeline and a Claude transcript.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

SPIKE = Path(__file__).resolve().parents[1] / "scripts" / "spikes" / "open_chat_spike.py"


@pytest.fixture(scope="module")
def spike():
    spec = importlib.util.spec_from_file_location("_pf_open_chat_spike_311", SPIKE)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses need the module registered
    spec.loader.exec_module(module)
    return module


def test_busy_periods_split_a_timeline_into_turns(spike):
    timeline = [
        (0.0, "idle"), (1.0, "running"), (5.0, "waiting"), (6.0, "idle"),
        (8.0, "launching"), (9.0, "idle"), (10.0, "running"),
    ]
    assert spike.busy_periods(timeline) == [(1.0, 6.0), (8.0, 9.0), (10.0, None)]


def test_received_prompts_are_what_claude_recorded_from_a_person(spike):
    records = [
        {"type": "user", "timestamp": "t1", "message": {"role": "user", "content": "first task"}},
        {"type": "user", "timestamp": "t2", "message": {"role": "user", "content": [
            {"type": "text", "text": "second task"}]}},
        {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "content": "tool output"}]}},
        {"type": "user", "isMeta": True, "message": {"role": "user", "content": "caveat"}},
        {"type": "attachment", "timestamp": "t3", "attachment": {
            "type": "queued_command", "commandMode": "prompt", "prompt": "sent while busy"}},
        {"type": "attachment", "attachment": {
            "type": "queued_command", "commandMode": "bash", "prompt": "ls"}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "done"}]}},
    ]
    text = "\n".join(json.dumps(r) for r in records) + "\nnot json\n"
    assert spike.received_prompts(text) == [
        ("user", "t1", "first task"),
        ("user", "t2", "second task"),
        ("queued_command", "t3", "sent while busy"),
    ]
