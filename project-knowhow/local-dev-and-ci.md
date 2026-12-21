# Local Dev, Arca Proxies & CI Know-How

Verified lessons from Issue #1 on this Databricks Arca host.

## `uv` Offline Runs After Editing `pyproject.toml`
- Editing `pyproject.toml` causes plain `uv run pytest` to try re-resolving build deps (`hatchling`) against public `pypi.org`, which fails DNS on this Arca.
- Workflow:
  - In a fresh worktree on Arca where `uv.lock` already has public `files.pythonhosted.org` URLs, `uv sync --frozen` fails because public PyPI is firewalled. Install the locked set without syncing: `uv venv --python 3.11 --allow-existing .venv && uv export --frozen --no-hashes --dev > .venv/codaf-req.txt && uv pip install --index-url https://pypi-proxy.cloud.databricks.com/simple -r .venv/codaf-req.txt` (the requirements file stays inside the worktree, so parallel worktrees don't share one) (AGENTS.md §4).
  - **Pitfall (#200):** `UV_DEFAULT_INDEX=<proxy> uv sync --python 3.11 --dev`, the old AGENTS.md §4 command, rewrites `uv.lock` with `pypi-proxy.cloud.databricks.com` URLs (seen again 2026-12-20), and a later `git checkout -- uv.lock` is easy to forget; `git diff --stat uv.lock` must be empty before every commit.
  - When intentionally adding/updating dependencies: `UV_DEFAULT_INDEX="https://pypi-proxy.cloud.databricks.com/simple" uv lock --python 3.11` followed by `uv run --no-sync python scripts/rewrite_lockfiles.py`.
  - For fast local test/lint runs with unchanged deps: `uv run --no-sync pytest -v` and `uv run --no-sync ruff check backend scripts tests`.

## Clean Public Lockfiles (`scripts/rewrite_lockfiles.py`)
- Both `uv lock` (with `UV_DEFAULT_INDEX`) and `npm install` (with Arca's global `/usr/local/etc/npmrc`) write `pypi-proxy.cloud.databricks.com` / `npm-proxy.cloud.databricks.com` URLs into `uv.lock` and `frontend/package-lock.json`.
- Always run `uv run --no-sync python scripts/rewrite_lockfiles.py` before committing lockfile updates, then run `uv run --no-sync python scripts/audit_marketplace_build.py` (which fails CI if any `cloud.databricks.com` hostname remains in a lockfile or if Night Owl or PAT-minting code enters `backend/codaf/`).
- `npm audit` works through the Arca npm proxy. A dependency bump (`npm install --save-dev x@y`) rewrites every `resolved` URL in the lockfile to the proxy, so rewrite before you commit. The vitest advisories (GHSA-82fw-gwwq-j7x9, GHSA-qxg6-89mg-rqv8, and tinypool's GHSA-5gmw-xhrv-c9v3 / GHSA-85c8-ppgw-ccpr) have no 3.x fix. `vitest@^4.1.12` is the minimum fix; it keeps vite 6 and drops tinypool. Vitest 5 requires Node `^22.12`. Vitest is dev-only, so the built `dist/` is byte-identical across the bump.

## DAB Schema Placement
- `user_api_scopes` (`model-serving`, `sql`, `genie`, `files`, `vector-search`) belongs on the `resources.apps.<name>` object in root `databricks.yml`, **not** in `app.yaml`.
- `app.yaml` sets `command: ["python", "-m", "codaf.server"]` and `PYTHONPATH: backend` so the `backend/codaf/` layout imports cleanly without editable install assumptions in the Apps runtime.

## Generated design documents (#200)
- `docs/design/home-launch/{reference,design}.html` are git-ignored build outputs. After `npm ci` in `frontend/`:
  `python3 docs/design/home-launch/build.py frontend/node_modules/@fontsource/dm-sans/files frontend/node_modules/@fontsource/dm-mono/files` rebuilds `reference.html` byte-identically. For `design.html`, first convert each `shots/*.png` with `ffmpeg -i <png> -c:v libwebp -quality 84 <dir>/<name>.webp`, then run `build_design.py <dm-sans dir> <dm-mono dir> <dir>`; only the embedded WebP bytes differ between encoder versions.
