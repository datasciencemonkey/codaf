# PartyFact validation edition: handover

A narrow version of PartyFact that lets one named person at a partner validate their integration, keep it current each year, and send Databricks a report. **This is a design. None of it is merged into the app yet.**

Read in this order:

1. [design-spec.md](design-spec.md): start at "Read this first". Decisions, tables, build plan, acceptance tests and open questions.
2. [implementation-guide.md](implementation-guide.md): how to build each part, what was tested and what was not.
3. [tested-code.md](tested-code.md): the core validation files that ran in a scratch copy.
4. [validation-core.patch](validation-core.patch): the same code as a patch, plus the developer mode flag, the migration and the `evidence/tree.py` change. Made against `d7c132c`.

## Rules for the agent building this

- Follow [`AGENTS.md`](../../AGENTS.md). Where these files conflict with the current code, stop and say so.
- Anything marked **Proposed** is a default, not a final decision.
- Do not start work that depends on an open question. Q1, whether the read-only repo review may run inside the app, is still open and conflicts with a non-goal in `GOALS.md`.
- Treat the patch as a starting point. It needs its own tests, and most existing tests of developer features need the flag turned on. Regenerate `uv.lock` for the new `dbos` dependency.
- Do not apply the whole patch in one pull request. Follow the build order in the guide.
