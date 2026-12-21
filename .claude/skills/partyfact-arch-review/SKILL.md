---
name: partyfact-arch-review
description: Rerun the PartyFact (codaf) architecture review. A Fable subagent scores the app out of 10 from three points of view (end-user delight, Databricks enterprise architect, partner ISV), with evidence-backed strengths, gaps and ranked recommendations. The dated report goes in docs/architecture-reviews/ and is compared with the previous one, showing score deltas and which earlier recommendations have landed. Use this whenever the owner asks for an architecture review, a scorecard, a "how are we doing" check on PartyFact or codaf, a re-score after a batch of merges, a check on whether the earlier review's recommendations moved the scores, or before a partner-team demo or Marketplace submission, even if they don't say "architecture review".
---

# PartyFact architecture review

This reruns the same three-lens review each time, so the scores stay comparable over time. The value is in the trend: what moved, why it moved, and what's still open. Keep the brief stable, and only change it when the owner asks, because a changed brief breaks comparability.

## Inputs (all optional)

- **Repo:** this repository (`git rev-parse --show-toplevel`; GitHub `datasciencemonkey/codaf`). The skill lives in it at `.claude/skills/partyfact-arch-review/`.
- **Ref:** the default is `origin/main`. The owner may name a branch or SHA.
- **Focus:** the owner may ask for one lens only. Still score all three, but go deeper on that one.

## Steps

1. **Pin what's being reviewed.**
   - Run `git -C <repo> fetch -q origin`.
   - Record `SHA=$(git -C <repo> rev-parse --short <ref>)` and today's date (`YYYY-MM-DD`).
   - The main clone's working tree is often behind, so the reviewer must read `<ref>`, not the working tree.

2. **Find the previous report.** Take the newest file in `<repo>/docs/architecture-reviews/` (files are named `YYYY-MM-DD.md`, plus `-2`, `-3` and so on for repeat runs on the same day). Read its scores with:
   `python3 <repo>/.claude/skills/partyfact-arch-review/scripts/scores.py <previous-report>`.
   If there's no previous report, this is the baseline, so skip the comparison parts.

3. **Choose the output path.** Use `<repo>/docs/architecture-reviews/<date>.md`; if that exists, add `-2`, `-3` and so on. These reports stay **untracked** (`docs/architecture-reviews/*.md` is git-ignored), so commit one only if the owner asks, and then through a PR per AGENTS.md. Run this from the main clone, where earlier reports are kept, not from a fresh worktree.

4. **Launch the reviewer.**
   - Use the Agent tool with `model: "fable"` and `run_in_background: true`.
   - The prompt is `references/review-brief.md`, filled in with the repo, ref, SHA, date, output path and previous report path.
   - The review is read-only, because a review that edits code isn't a review. Don't do the review yourself in the main session, since the owner's rule is that the Director delegates.

5. **When it returns**, check the report exists and parses:
   `python3 <repo>/.claude/skills/partyfact-arch-review/scripts/scores.py <new-report> --compare <previous-report>`.
   If the script can't find the scores, the report broke the template; resume the same subagent with SendMessage and ask it to fix the headings.

6. **Tell the owner**, briefly and in plain words:
   - a score table (overall and each lens), with deltas against the last review;
   - what moved and why, in one line each;
   - the top 5 recommendations, marking the quick wins;
   - the 3 biggest risks;
   - which earlier recommendations have landed, and which are still open.

   Offer to file the quick wins as issues and hand them to factory workers. Ask before filing, and flag any recommendation that reverses an owner decision (for example token scopes, or GitHub as an App). Those need the owner's call, not a worker's.

## Notes

- The reviewer judges the UI from code and from the CUJ tour (`docs/partyfact-cuj-tour.html`, self-contained). It must not run the live app, deploy, or touch Sandboxes.
- If GOALS.md or AGENTS.md changed since the last review, mention it, because a moved goalpost can explain a score change.
- See `references/review-brief.md` for the full brief and the report template the score script expects.
