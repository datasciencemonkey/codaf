"""TDD (#187): PartyFact's own workspace-URL and warehouse scan, beside upstream validate_pwaf.

Upstream's hard-coded-value check skips every line containing ``//`` (so every ``https://``
line), which lets a hard-coded workspace URL pass. The vendored validator stays byte-for-byte;
this scan is a separate check in the evidence pack.
"""

from __future__ import annotations

import time
from pathlib import Path

from codaf.evidence import HeadTree, build_evidence_pack, run_validate_pwaf
from codaf.evidence.url_scan import URL_SCAN_ITEM, scan_workspace_urls
from codaf.skills.partner import Track
from test_evidence_pack_181 import GOOD_CONNECTOR


def _tree(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


def test_scan_flags_hard_coded_hosts_and_warehouses_even_on_lines_with_slashes(
    tmp_path: Path,
) -> None:
    root = _tree(
        tmp_path,
        {
            "connector.py": (
                'import os\n'
                'HOST = os.environ["DATABRICKS_HOST"]\n'
                'ENDPOINT = "https://acme-prod.azuredatabricks.net"  # prod\n'
                'docs = "e.g. https://adb-1.2.azuredatabricks.net"\n'
                'tmpl = "https://<workspace>.cloud.databricks.com"\n'
                'acct = "https://accounts.cloud.databricks.com"\n'
            ),
            "src/client.ts": (
                'const host = "https://dbc-a1b2c3d4-e5f6.cloud.databricks.com"; // AWS\n'
            ),
            "conf/app.yaml": (
                "http_path: /sql/1.0/warehouses/0123abcd4567ef89\n"
                'warehouse_id: "a1b2c3d4e5f60718"\n'
                "gcp: https://1234567890123456.7.gcp.databricks.com\n"
            ),
            "README.md": "Point it at https://acme.cloud.databricks.com\n",
            "node_modules/x.js": 'u = "https://acme.cloud.databricks.com"\n',
        },
    )
    result = scan_workspace_urls(root)
    assert result["found"] is True and result["hits_total"] == 5
    assert [(h["path"], h["line"], h["label"]) for h in result["hits"]] == [
        ("conf/app.yaml", 1, "warehouse id"),
        ("conf/app.yaml", 2, "warehouse id"),
        ("conf/app.yaml", 3, "GCP workspace URL"),
        ("connector.py", 3, "Azure workspace URL"),
        ("src/client.ts", 1, "AWS workspace URL"),
    ]
    assert result["hits"][4]["text"].startswith('const host = "https://dbc-a1b2c3d4-e5f6.')


def test_scan_is_linear_on_hostile_whitespace(tmp_path: Path) -> None:
    """Upstream's URL lookahead is quadratic on whitespace runs; this scan must not be."""
    line = "x = 'https://acme.cloud.databricks.com" + " " * 200_000 + "#'\n"
    root = _tree(tmp_path, {"slow.py": line * 3})
    started = time.monotonic()
    assert scan_workspace_urls(root)["hits_total"] == 3
    assert time.monotonic() - started < 2.0


def test_pack_fails_a_connector_upstream_passes_with_a_hard_coded_url(tmp_path: Path) -> None:
    files = {
        **GOOD_CONNECTOR,
        "connector.py": GOOD_CONNECTOR["connector.py"]
        + 'ENDPOINT = "https://acme-prod.azuredatabricks.net"\n',
    }
    root = _tree(tmp_path / "tree", files)
    assert run_validate_pwaf(root)["overall"] == "PASS"  # the upstream gap (#181 open item)
    tree = HeadTree("a" * 40, root, len(files), 0, (), 0, False)
    pack = build_evidence_pack(
        track=Track.CONNECTED_ISV, tree=tree, run_id="r1", repo="acme/connector",
        base_sha="b" * 40, pr_url=None,
    )
    data = pack.event_data()
    assert data["pwaf"]["overall"] == "FAIL"
    assert data["url_scan"] == {"found": True, "hits_total": 1}
    overview = pack.files[0].data.decode()
    assert f"| FAIL | {URL_SCAN_ITEM} |" in overview
    assert "connector.py:5 (Azure workspace URL)" in overview
