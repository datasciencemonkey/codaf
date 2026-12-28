---
description: What the app may say once a package is sent (#438), where those words live, and why a checklist that is in use gets a new version instead of an edit.
---
# After a send (#438)

- **"Sent" means: in the partner's own outbox volume.** Nothing tells Databricks, so the step
  `wait_for_databricks` has `who: "you"`. The code keeps its name because the contract may only grow. A
  receipt (#381) is what may change `who` to `databricks`; `TURN` in `words.ts` has the place for it.
- **The same thing is said in five places:** `_STEPS` in `api/validations.py`, `SENT` and `stageName` in
  `words.ts`, `_package` in `agent_state.py`, `prompt.py` (with its fixture in
  `tests/fixtures/agent-instructions/`) and `docs/INSTALL.md`. A test holds `SENT` to the server's words.
- **`package_path` comes from the package's row**, so older packages have it too. An approved row can also
  have an `outbox_path`, from a send that failed: only a `written` row counts (`sent_path`).
- **The app cannot know if the partner told anybody.** The step stays, so the list puts a validation
  that is still open before one that is sent.
- **Never edit a checklist file that validations use, not even a draft.** No code treats a draft
  differently. The file's hash is in the package's manifest and in `compared.asked_with`, so an edit takes
  back approvals and has every item compared again. `mcpm@2` differs from `mcpm@1` in `mcpm.review` only;
  validations that began with `mcpm@1` keep its words until a renewal or a new partner type.
