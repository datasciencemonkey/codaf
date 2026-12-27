# The Partner AI Dev-Kit in every Sandbox, chat runs included (#334)

Builds on `partner-skills-181.md` (the vendored kit, the track bundles, the evidence pack) and
`builtin-skills-pack-280.md` (the owner's one pack switch).

## Owner decision (2026-12-22)
The Dev-Kit (18 skills) goes into **every** run's Sandbox. Runs started from chat
(`developer/agent/tools.py` `dispatch_run`) create a factory with no track, so before this they got
the 39 Databricks skills and none of the kit. A chat run is not always trackless:
`dispatch_run` reuses the owner's oldest Sandbox factory for the repo (`_owner_repo_factory`),
which may carry a track set through `POST /api/factories`. So nothing keys on "came from chat",
only on the factory's track.

## What changed
- `codaf.skills.partner.partner_skills(track)`: the track's bundle, or `ALL_PARTNER_SKILLS` for
  None. `archive.worker_skill_sources` always returns two sources now. A track keeps its bundle
  (MCPM 8, Delta Sharing 9, Connected ISV and Built-On 18).
- An **unknown** raw track never reaches a Sandbox: the worker's
  `FactoryConfig.model_validate(factory["config"])` (`worker/loop.py`) rejects it first.
  `execution/sandbox.py` reads one as None only as a fallback.
- No-track archive: 57 skills, 558 files, 5.1 MB raw, 1.9 MB gz, built in 0.17 s: the same as
  Connected ISV, well under `MAX_SKILLS_TOTAL_BYTES` (16 MiB).
- The link-closure test walks `(None, *Track)`, so the no-track bundle is checked too (all 18 is
  closed by definition).
- **Pack off still removes them:** `build_worker_skills_archive(..., builtin=False)` packs no
  vendored skill on any track. `test_a_run_prepared_while_the_pack_is_off_gets_only_the_owners_added_skills`
  uses a no-track attempt, so it now proves the Dev-Kit goes too.
- **Agent view:** unchanged in behaviour. All 18 were already listed as `builtin_partner` /
  `in_use` (the view lists the pack, not per-run skills). The agent-view test now pins that, and
  the `BuiltinSkills.state` description says every run gets the kit (a prose-only regeneration of
  `shared/openapi.json`; the compat check passes, and the frontend's `schema.test.ts` accepts a
  contract that moved on).

## Evidence for a no-track run: none, and nothing claims a check
- The worker builds an evidence pack only when the run has a track (`worker/loop.py`, after
  `in_review`), because each pack follows a track template (PE naming). That is unchanged: a
  no-track run records **no** `evidence_pack` event (`test_worker_publish_145` asserts it).
  `RunView.evidence` is null, so the Floor shows no Evidence section and no verdict pill.
- The new risk: the kit's `build-report` skill (`pwaf-build-report`) tells the worker to write a
  `build_report.md` with a "PWAF Checklist". On a chat run that is agent-written and untrusted,
  and nothing in the app reads it as evidence.
- So `read_evidence` now separates the cases. With no pack, a run whose factory has no known
  track is `status: not_checked`, with a reason that says validate_pwaf, the URL scan and the
  User-Agent proof never ran and that a report the run wrote is its own unchecked claim. A
  tracked run without a pack yet, or an unknown run, stays `not_found`. The track is read from
  the factory's config (`config ->> 'track'`), the same source `RunView.track` uses.
- **Known limit (review, accepted):** that is the factory's track now, not the one the worker
  saw at dispatch (`cfg.track`). `POST /api/factories` replaces the whole config, and the UI's
  `createFactory` sends no track, so re-saving a tracked factory clears it. A tracked run that
  never got a pack would then read `not_checked` ("no validation track"), which is wrong about
  the run's track but still true that nothing checked it. The reverse case reads `not_found`
  and makes no claim either. If it matters, store the track on the run row at dispatch.

## Frontend follow-up (fe lane)
- `frontend/src/floor/agentSheetText.ts` `BUILTIN_NOTE` says "a run gets the Partner AI Dev-Kit
  skills its track needs". It should say that every run gets the Dev-Kit: a run with a track
  gets its track's bundle, and a run without one (a chat run) gets all 18. `npm run api:gen`
  picks up the new `BuiltinSkills.state` description.
- **Done in #339.** The note now reads "Every run gets the Databricks skills and the Partner AI
  Dev-Kit: a run with a track gets its track's Dev-Kit skills, and a run without one gets all of
  them." It says "all of them", not "all 18": the Partner AI Dev-Kit header right under it
  already shows the count from the view, and a number in the copy would go stale if the kit
  grows. `SkillList.test.tsx` pins the words; `schema.ts` was regenerated.

## Not done
- Giving chat runs a track (architecture-review recommendation #1) was not done. The owner chose
  the whole kit for no-track runs instead, so there is still no evidence pack for them. Building
  one would need a no-track template and PE's naming for it. That is an owner decision.
