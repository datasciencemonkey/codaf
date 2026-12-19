"""TDD tests for Issue #35: the broker's scoped model-serving token and the scope audit gate."""

from __future__ import annotations

from pathlib import Path

import httpx
import psycopg
import yaml
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from scripts.audit_marketplace_build import audit_repo

from codaf.auth.broker import DatabricksCredentialBroker, OAuthTokenBundle
from codaf.auth.cred_store import EncryptedCredentialStore

REPO_ROOT = Path(__file__).resolve().parents[1]


async def test_broker_issues_short_lived_model_serving_scoped_token(
    db_conn: psycopg.AsyncConnection,
) -> None:
    now = 1_700_000_000.0
    key = AESGCM.generate_key(bit_length=256)
    store = EncryptedCredentialStore(db_conn, active_key_id="v1", keys={"v1": key})
    await store.save(
        "databricks_oauth",
        OAuthTokenBundle(
            access_token="broad-user-token",
            refresh_token="refresh-1",
            access_expires_at=now + 1800,
            session_expires_at=now + 40000,
        ).to_dict(),
    )

    requested_scopes: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = req.content.decode("utf-8")
        requested_scopes.append(body)
        return httpx.Response(
            200,
            json={
                "access_token": "scoped-model-serving-tok",
                "refresh_token": "refresh-2",
                "expires_in": 3600,
            },
        )

    broker = DatabricksCredentialBroker(
        conn=db_conn,
        cred_store=store,
        token_endpoint="https://ws.cloud.databricks.com/oidc/v1/token",
        client_id="codaf-custom-app",
        transport=httpx.MockTransport(handler),
        clock=lambda: now,
    )
    tok = await broker.get_model_serving_token()
    assert tok == "scoped-model-serving-tok"
    assert requested_scopes and "scope=model-serving" in requested_scopes[0]

    # Cached within TTL (<= 1h)
    tok2 = await broker.get_model_serving_token()
    assert tok2 == "scoped-model-serving-tok"
    assert len(requested_scopes) == 1


def test_databricks_yml_scopes_trimmed_and_marketplace_audit_blocks_all_apis_and_cli(
    tmp_path: Path,
) -> None:
    dab = yaml.safe_load((REPO_ROOT / "databricks.yml").read_text(encoding="utf-8"))
    scopes = dab["resources"]["apps"]["codaf_app"]["user_api_scopes"]
    assert set(scopes) == {"model-serving", "ai-gateway", "genie", "files"}
    assert "vector-search" not in scopes

    # Real repo passes Marketplace audit
    assert audit_repo(REPO_ROOT) == []

    # Synthetic repo with all-apis or databricks-cli in backend/codaf fails audit
    (tmp_path / "databricks.yml").write_text(
        (REPO_ROOT / "databricks.yml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    (tmp_path / "app.yaml").write_text(
        (REPO_ROOT / "app.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    bad = tmp_path / "backend" / "codaf" / "bad.py"
    bad.parent.mkdir(parents=True)
    bad.write_text('SCOPE = "all-apis"\nCLIENT = "databricks-cli"\n', encoding="utf-8")
    errs = audit_repo(tmp_path)
    assert any("all_apis" in e for e in errs)
    assert any("databricks_cli" in e for e in errs)
