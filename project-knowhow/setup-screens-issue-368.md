---
description: Words for a fresh install that is not ready: where they live, and what advice really works
---
# Setup screens (#368)

- The words are in `backend/codaf/auth/setup_help.py`, one `SetupHelp` per locked state. An error
  carries both: `help` (what a partner reads) and `reason` (technical, folded under "Details for
  support"). A new locked state needs its own `SetupHelp`; without one it gets the general words.
- `SetupHelp.developer` reaches the browser only in developer mode. A Marketplace install cannot
  set a variable, so never tell a partner to.
- **Binding `codaf-cred-key` does not help while the app's own secret is unreadable or malformed.**
  `_with_app_scope_key` still reads that secret and locks on anything but "not found". The fix is
  Can read on the app's scope, or the original value. Adding that scope as a secret resource under
  *another* resource key should grant the read (public docs; not tried live).
- A database that cannot be reached at boot has **no screen**: the process exits and Databricks
  shows its own page. Only the app log can speak, so `serve_app` logs what to do and re-raises.
- Click paths come from the public Databricks Apps docs: *Settings > Resources > + Add resource*,
  *Overview > Share*. Database variables are set at deploy, so a restart follows a new resource.
- The box heading follows `who` (`_HEADINGS`), and whom to contact when stuck is one constant
  (`_GET_HELP`). `docs/INSTALL.md` names the headings, so change both.
- The page test for a Marketplace install is in `tests/test_setup_help_368.py`: the claim journey in
  `test_e2e_floor_cuj.py` runs a developer build, so it cannot see a missing partner line.
- A 5xx text reaches the page only if it is in `SERVER_SENTENCES` in `claim.js`, matched exactly. A
  shape filter is not enough: plain words can be a secret too.
