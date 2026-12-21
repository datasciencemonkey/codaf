# Review brief (fill in the {placeholders} and pass it to the Fable subagent as is)

Review PartyFact's architecture and score it from three points of view. The review is read-only: don't edit, commit or push anything except the report file, and don't run live services, deploy, or touch Sandboxes.

**What PartyFact is.** PartyFact is the repo `datasciencemonkey/codaf`, cloned at `{repo}`. Review `{ref}` at `{sha}`. Read it with `git -C {repo} show {ref}:<path>`, because the clone's working tree may be behind.

It's a partner validation factory, run as a Databricks App:
- The owner tells one long-running Agent Bricks agent what to validate.
- Each run goes to a Databricks Sandbox. Its worker is an Omnigent session, and the run comes back as a GitHub pull request with evidence.
- Business and context questions go to Genie One, through the Genie MCP.
- The stack is FastAPI with Lakebase Postgres, and React 19 with GSAP and three.js.
- The frontend and backend factories trade capability only through a generated contract in `shared/`.

**Read:**
- `GOALS.md` and `AGENTS.md`, especially §2 invariants, §3 layout, §5 workflow and §6 platform facts.
- `PRODUCT.md`, and `project-knowhow/README.md`. Skim the know-how files it indexes that matter to each lens.
- `docs/superpowers/specs/2026-12-20-partyfact-floorplan-design.md` (skim) and `frontend/DESIGN.md`.
- `databricks.yml`, `app.yaml`, `backend/codaf/` and `shared/`.
- `frontend/src/`, especially the Floor, the agent panel and `api/`.
- Recent history: `git log --oneline -60 {ref}`.
- Open issues: `gh issue list --repo datasciencemonkey/codaf --state open --limit 60`. This is read-only.
- Optionally the CUJ tour, `{repo}/docs/partyfact-cuj-tour.html`. It's self-contained, and you can open it in headless Chrome at `/usr/bin/google-chrome`.

**The previous review:** `{previous_report}`, or "none, this is the baseline". When there is one, read it first, then for each of its recommendations decide: done (cite the PR or commit), partly done, or still open. Score fresh from the evidence rather than anchoring on the old numbers. Then explain each change in score.

**The three lenses.** Score each one out of 10, with a one-line verdict.

1. **End-user delight.** The owner is a partner engineer, or a Databricks partner-team member validating partner work. Consider:
   - time to the first pull request, and dead ends;
   - how clearly each run's state shows, and how obvious the controls are;
   - the factory or game feel;
   - trust: honest links and states;
   - speed, and use on a phone;
   - recovery from restarts, GitHub disconnects and sign-in expiry.
2. **Databricks enterprise architect.** Consider:
   - security posture: OBO, device code, no PATs, Sandbox hardening, pf-guard, token scope;
   - Marketplace readiness;
   - governance: Unity Catalog, audit, Lakebase;
   - reliability: leader election, fencing, restart recovery, idempotency;
   - operability, observability and cost controls;
   - scalability;
   - fit with Apps, Sandboxes, Agent Bricks, Unity Gateway and Genie;
   - contract discipline and test strategy.
3. **Partner ISV.** The partner company whose product is being validated. Consider:
   - the value delivered, and the quality and credibility of the evidence;
   - how easy it is to adopt and install;
   - fit with their repos and CI;
   - safety of their code and credentials;
   - transparency (Omni transcripts, PRs), and control (approvals, the skill pack switch, reusable Sandboxes);
   - what would make them trust it or reject it.

**For each lens:**
- 3–5 strengths and 3–5 gaps. Each cites evidence as `file:line`, or as a PR or issue number.
- A recommendations table with columns `# | Recommendation | Lift | Size | Lane | Quick win`:
  - Lift is the expected gain in score points.
  - Size is S, M or L.
  - Lane is frontend, backend or contract.

**Then:**
- an overall score;
- the top 5 cross-lens recommendations, in priority order;
- the 3 biggest risks;
- flag any recommendation that would reverse a decision recorded in GOALS.md or AGENTS.md as **needs owner decision**.

Be candid and specific, with no generic advice, and keep to plain language and under 1,700 words.

**Report template.** Keep these headings exactly, because a score script parses them:

```
# PartyFact architecture review ({date})

Reviewed `{ref}` at `{sha}`. <one line on method: read-only, what was and wasn't run>

**Overall: <score> / 10.** <two-sentence summary>

## Since the last review
<only when there is a previous review: a score-delta table (lens | before | now | why), then the earlier recommendations marked done / partly / open with evidence>

## 1. End-user delight: <score> / 10
## 2. Databricks enterprise architect: <score> / 10
## 3. Partner ISV: <score> / 10
## Top 5 cross-lens recommendations
## The 3 biggest risks
```

Scores are numbers like `6.5`. Write the report to `{output_path}` and return the same report as your final message.
