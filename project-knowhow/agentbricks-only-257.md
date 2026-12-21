# Agent Bricks is the only main agent (#257)

Owner decision: the embedded Agent Bricks main agent (`codaf.agentbricks`) is the one main
agent, Marketplace included. S9 (#249) removes the Factories form and the Attention Queue, the
orchestrator's only ways to a run (it has no `dispatch_run`), so this had to land first.

## PR A: the default flip
- `CODAF_MAIN_AGENT` defaults to `agentbricks` in `config.py` (`load_settings` and the
  `Settings` field) and in the DAB `main_agent` variable; the `marketplace` target pins it and
  the `dev` override is gone (it equalled the default). `app.yaml` stays silent: a Marketplace
  listing boots from it alone, so the code default is what a listing runs.
- `scripts/audit_marketplace_build.py` now pins `agentbricks` (variable default, marketplace
  target, and `app.yaml` when it sets the env var) and, in both forms (working tree and
  `--git-ref`), refuses a `pyproject.toml` that does not list `databricks-agentbricks` and
  `openai-agents` as unconditional `[project].dependencies` (a dev group, an extra or an
  environment marker would leave them out of a runtime install). The default main agent imports
  both when the slot is built at boot.
- **The Marketplace-synced tree could not build the project** (review, #257): `pyproject.toml`
  had `readme = "AGENTS.md"`, which the `marketplace` target excludes, and hatchling refuses a
  missing readme (`uv build` → `OSError: Readme file does not exist: AGENTS.md`). The dev target
  syncs `AGENTS.md`, so dev deploys never showed it. The readme is now `README.md` (synced), and
  the audit refuses a readme the target excludes. How the Apps runtime installs a
  `pyproject.toml` app (`uv sync`, which builds the project) is not verified here.
- Recipe that proves the Marketplace tree carries the agent's packages, offline of the app: copy
  `stage_marketplace_files(root, dab)` to a temp dir, `uv build --wheel --offline` there, make a
  fresh venv from `uv export --frozen --no-dev --no-hashes --no-emit-project` (proxy index via
  `uv pip install`), then `PYTHONPATH=backend python -c "import codaf.agentbricks.agent"` from the
  staged dir (the app runs from `backend/`, as `app.yaml` says; the wheel lacks `shared/`, so
  importing from the installed wheel fails on the A2UI catalog). pytest is absent there, as it
  should be.
- **The flip moves every CUJ that boots `bootstrap_runtime`.** With no `CODAF_MAIN_AGENT` in
  their `load_settings` dict they now get an `AgentBricksMainAgent` pointed at the CUJ's
  loopback "workspace" (the secure-code IdP), so a CUJ that mocks only the orchestrator's model
  (`orchestrator_transport`) sends its chat turn to nowhere and times out (the agent panel, the
  first run, the v1 loop and the secure-code sign-in CUJs). They pin
  `CODAF_MAIN_AGENT=orchestrator` until the orchestrator retires; a CUJ that registers its own
  `main_agent` component (S9's first session) is unaffected, because an overridden slot never
  reads the setting. The fast suite did not notice the flip at all: only the chrome job does.
- `CODAF_MAIN_AGENT=orchestrator` on the process env does not reach those CUJs: they build
  settings from a literal dict, not `os.environ`.
