"""TDD tests for FastAPI SPA static serving with strict CSP and path-traversal protection."""

from __future__ import annotations

from pathlib import Path

import httpx

from codaf.app import create_main_app
from codaf.config import load_settings
from codaf.protocols import FakeCredentialBroker, InMemoryWebAuthnStore


async def test_spa_static_serving_enforces_csp_and_blocks_traversal(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><html><body>CoDAF SPA</body></html>")
    (dist / "assets" / "app.js").write_text("console.log('ok');")
    (tmp_path / "secret.txt").write_text("do-not-leak")

    settings = load_settings(
        {
            "CODAF_DEV_MODE": "false",
            "CODAF_OWNER_USER": "owner-42",
            "CODAF_APP_HOST": "codaf.cloud.databricksapps.com",
            "CODAF_ALLOW_IN_MEMORY_WEBAUTHN": "true",
        }
    )
    app = create_main_app(
        settings=settings,
        webauthn_store=InMemoryWebAuthnStore(),
        broker=FakeCredentialBroker(),
    )
    app.state.frontend_dist_dir = dist

    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(
        transport=transport,
        base_url="https://codaf.cloud.databricksapps.com",
    ) as client:
        r = await client.get("/", headers={"X-Forwarded-User": "owner-42"})
        assert r.status_code == 200
        assert "CoDAF SPA" in r.text
        csp = r.headers["content-security-policy"]
        assert "script-src 'self'" in csp
        assert "img-src 'self' data:" in csp
        assert "media-src 'none'" in csp

        js = await client.get("/assets/app.js", headers={"X-Forwarded-User": "owner-42"})
        assert js.status_code == 200
        assert "console.log" in js.text

        # Path traversal blocked
        trav = await client.get(
            "/assets/../../secret.txt",
            headers={"X-Forwarded-User": "owner-42"},
        )
        assert trav.status_code == 404
