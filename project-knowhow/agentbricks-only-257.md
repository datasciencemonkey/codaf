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
  target, and `app.yaml` when it sets the env var) and refuses a `pyproject.toml` whose
  `[project].dependencies` lacks `databricks-agentbricks` or `openai-agents`, in both forms
  (working tree and `--git-ref`). Marketplace installs only the project's runtime dependencies
  from `uv.lock` (the target syncs `pyproject.toml` and `uv.lock`), and the default main agent
  imports both packages when the slot is built at boot. Check by hand:
  `uv export --frozen --no-dev --no-hashes | grep -E 'databricks-agentbricks|openai-agents'`.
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
