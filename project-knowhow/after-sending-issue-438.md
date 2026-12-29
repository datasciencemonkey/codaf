---
description: What the app may say once a package is sent (#438), where those words live, and why a checklist that is in use gets a new version instead of an edit.
---
# After a send (#438)

- **"Sent" means: in the partner's own outbox volume.** Nothing tells Databricks, so the step
  `wait_for_databricks` has `who: "you"`, and `"databricks"` only by the partner's own word (#511). The code keeps its name because the contract may only grow. A
  receipt (#381) is what may change `who` to `databricks`; `TURN` in `words.ts` has the place for it.
- **The same thing is said in five places:** `_STEPS` in `validation/next_step.py`, `SENT` and `stageName` in
  `words.ts`, `_package` in `agent_state.py`, `prompt.py` (with its fixture in
  `tests/fixtures/agent-instructions/`) and `docs/INSTALL.md`. A test holds `SENT` to the server's words.
- **The partner hands the file over by hand (#515):** see `download-issue-515.md`.
- **`package_path` comes from the package's row**, so older packages have it too. An approved row can also
  have an `outbox_path`, from a send that failed: only a `written` row counts (`sent_path`).
- **The app cannot know if the partner told anybody.** So never write "Databricks does not have it": that can become
  untrue without the app hearing of it (#511). "I told them" stores `told_at` on the check, shown as what they said.
- **Never edit a checklist file that validations use, not even a draft.** No code treats a draft
  differently. The file's hash is in the package's manifest and in `compared.asked_with`, so an edit takes
  back approvals and has every item compared again. `mcpm@2` differs from `mcpm@1` in `mcpm.review` only;
  validations that began with `mcpm@1` keep its words until a renewal or a new partner type.
