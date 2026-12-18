# Local Dev, Arca Proxies & CI Know-How

Verified lessons from Issue #1 on this Databricks Arca host.

## `uv` Offline Runs After Editing `pyproject.toml`
- Editing `pyproject.toml` causes plain `uv run pytest` to try re-resolving build deps (`hatchling`) against public `pypi.org`, which fails DNS on this Arca.
- Workflow:
  - In a fresh worktree on Arca where `uv.lock` already has public `files.pythonhosted.org` URLs, `uv sync --frozen` fails because public PyPI is firewalled. Instead run `UV_DEFAULT_INDEX="https://pypi-proxy.cloud.databricks.com/simple" uv sync --python 3.11 --dev && git checkout -- uv.lock` (restoring the clean public lockfile immediately).
  - When intentionally adding/updating dependencies: `UV_DEFAULT_INDEX="https://pypi-proxy.cloud.databricks.com/simple" uv lock --python 3.11` followed by `uv run --no-sync python scripts/rewrite_lockfiles.py`.
  - For fast local test/lint runs with unchanged deps: `uv run --no-sync pytest -v` and `uv run --no-sync ruff check backend scripts tests`.

## Clean Public Lockfiles (`scripts/rewrite_lockfiles.py`)
- Both `uv lock` (with `UV_DEFAULT_INDEX`) and `npm install` (with Arca's global `/usr/local/etc/npmrc`) write `pypi-proxy.cloud.databricks.com` / `npm-proxy.cloud.databricks.com` URLs into `uv.lock` and `frontend/package-lock.json`.
- Always run `uv run --no-sync python scripts/rewrite_lockfiles.py` before committing lockfile updates, then run `uv run --no-sync python scripts/audit_marketplace_build.py` (which fails CI if any `cloud.databricks.com` hostname remains in a lockfile or if Night Owl/PAT code enters `backend/codaf/`).

## DAB Schema Placement
- `user_api_scopes` belongs in root `databricks.yml`, **not** in `app.yaml`. Since #131 it is set per target (`targets.<t>.resources.apps.codaf_app.user_api_scopes`), because DAB concatenates a shared list into every target. See `unity-catalog-scope-131.md`.
- `app.yaml` sets `command: ["python", "-m", "codaf.server"]` and `PYTHONPATH: backend` so the `backend/codaf/` layout imports cleanly without editable install assumptions in the Apps runtime.
