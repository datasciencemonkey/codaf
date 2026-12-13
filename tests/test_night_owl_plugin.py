"""TDD tests for separate extras/codaf_night_owl plugin and Marketplace exclusion."""

from __future__ import annotations

import sys
from pathlib import Path

import httpx
import pytest
from scripts.audit_marketplace_build import audit_repo

EXTRAS_SRC = Path(__file__).resolve().parent.parent / "extras" / "codaf_night_owl"
if str(EXTRAS_SRC) not in sys.path:
    sys.path.insert(0, str(EXTRAS_SRC))


async def test_night_owl_atomic_rotation_rollback_and_disable() -> None:
    from codaf_night_owl.rotator import NightOwlError, NightOwlRotator

    created_seq = 0
    revoked: list[str] = []
    fail_verify = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal created_seq
        p = request.url.path
        if p.endswith("/api/2.0/token/create"):
            created_seq += 1
            return httpx.Response(
                200,
                json={
                    "token_value": f"dapi_rot_{created_seq}",
                    "token_info": {"token_id": f"tid-{created_seq}"},
                },
            )
        if p.endswith("/api/2.0/preview/scim/v2/Me"):
            if fail_verify:
                return httpx.Response(401, text="verify failed")
            return httpx.Response(200, json={"userName": "owner@example.com"})
        if p.endswith("/api/2.0/token/delete"):
            import json

            tid = json.loads(request.content.decode("utf-8"))["token_id"]
            revoked.append(tid)
            return httpx.Response(200, json={})
        return httpx.Response(404)

    rot = NightOwlRotator(
        workspace_host="https://ws.cloud.databricks.com",
        transport=httpx.MockTransport(handler),
    )
    assert rot.enabled is False

    # 1. Enable bootstraps first short-lived token (600s) and verifies it
    st = await rot.enable(bootstrap_token="dapi_boot")
    assert st["enabled"] is True
    assert rot.current_token == "dapi_rot_1"
    assert rot.current_token_id == "tid-1"

    # 2. Normal rotation: create tid-2 -> verify -> swap -> revoke tid-1
    await rot.rotate_once()
    assert rot.current_token == "dapi_rot_2"
    assert rot.current_token_id == "tid-2"
    assert revoked == ["tid-1"]

    # 3. Verify failure rollback: creates tid-3, verify fails -> revokes tid-3, keeps tid-2 active!
    fail_verify = True
    with pytest.raises(NightOwlError, match="verify"):
        await rot.rotate_once()
    assert rot.current_token == "dapi_rot_2"
    assert rot.current_token_id == "tid-2"
    assert revoked == ["tid-1", "tid-3"]

    # 4. Disable revokes active tid-2 and clears memory
    fail_verify = False
    await rot.disable()
    assert rot.enabled is False
    assert rot.current_token is None
    assert revoked == ["tid-1", "tid-3", "tid-2"]


def test_night_owl_plugin_exposes_router_and_marketplace_audit_still_passes() -> None:
    from codaf_night_owl.plugin import NightOwlAuthPlugin

    plugin = NightOwlAuthPlugin()
    assert plugin.name == "night-owl"
    router = plugin.get_router()
    paths = {getattr(r, "path", "") for r in router.routes}
    assert "/api/auth/night-owl/status" in paths
    assert "/api/auth/night-owl/enable" in paths
    assert "/api/auth/night-owl/disable" in paths

    # Marketplace audit MUST still pass because Night Owl lives strictly in extras/
    repo_root = Path(__file__).resolve().parent.parent
    assert audit_repo(repo_root) == []
