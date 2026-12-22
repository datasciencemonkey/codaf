"""TDD (#314): Message the worker, the app's side of the run's Omni session and its transcript.

``OmniSessions`` posts the owner's message to the run's own session (the wrapper's
``message_event`` shape) and reads its status, on the owner's secure-code credential. Omnigent
cannot say whether a message arrived or what the worker answered (#311), so both are read from
the run's Claude transcript in the Sandbox (``messaging.TRANSCRIPT_PY``).
"""

from __future__ import annotations

import json

import httpx
import pytest

from codaf.execution import omni
from codaf.execution.codaf_wrapper import message_event
from codaf.interfaces.credentials import BrokerCredentialProvider
from codaf.protocols import FakeCredentialBroker

WSID = "7474645105283837"
HOST_ID = "b9d76fce1826407faecdf7bf1d797dfd"
SESSION = "2191518998669678"
WS = "https://example.cloud.databricks.com"


def _sessions(answer: int, seen: list[httpx.Request], state: str = "RUNNING") -> omni.OmniSessions:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(answer, json={"queued": True, "pending_id": "pending_" + "0" * 32})

    provider = BrokerCredentialProvider(FakeCredentialBroker(token="owner-token", state=state))
    return omni.OmniSessions(WS, WSID, provider, transport=httpx.MockTransport(handler))


@pytest.mark.parametrize(
    ("answer", "kind"),
    [(202, None), (403, "signed_out"), (404, "gone"), (503, "unreachable"), (409, "refused")],
)
async def test_a_message_goes_to_the_runs_own_session_as_the_owner(
    answer: int, kind: str | None
) -> None:
    seen: list[httpx.Request] = []
    sessions = _sessions(answer, seen)
    if kind is None:
        await sessions.post_message(HOST_ID, SESSION, "Add a retry too")
    else:
        with pytest.raises(omni.OmniCallError) as failed:
            await sessions.post_message(HOST_ID, SESSION, "Add a retry too")
        assert (failed.value.kind, failed.value.status) == (kind, answer)
    [request] = seen
    assert (request.method, request.url.path) == (
        "POST", f"/api/2.0/omnigent/v1/sessions/{SESSION}/events")
    assert request.headers["Authorization"] == "Bearer owner-token"
    assert request.headers["X-Databricks-Org-Id"] == WSID
    assert request.headers["X-Databricks-Omnigent-Slice-Key"] == HOST_ID
    assert json.loads(request.content) == message_event("Add a retry too")


async def test_nothing_is_sent_for_an_id_that_is_not_plain_or_while_signed_out() -> None:
    seen: list[httpx.Request] = []
    sessions = _sessions(202, seen)
    for host_id, session_id in ((HOST_ID, SESSION + "\n"), (HOST_ID, "../1"), ("x" * 32, SESSION)):
        with pytest.raises(omni.OmniCallError) as refused:
            await sessions.post_message(host_id, session_id, "hi")
        assert refused.value.kind == "invalid"
        with pytest.raises(omni.OmniCallError):
            await sessions.session_status(host_id, session_id)
    with pytest.raises(omni.OmniCallError) as signed_out:
        await _sessions(202, seen, state="EXPIRED").post_message(HOST_ID, SESSION, "hi")
    assert signed_out.value.kind == "signed_out"
    assert seen == []
