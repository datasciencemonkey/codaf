# PartyFact goals

Read this first. It says what the project is for; [`AGENTS.md`](AGENTS.md) says how to build it.

## What PartyFact is, and who it is for

PartyFact is a partner validation factory, run as a Databricks App. It is for a partner engineer whose product must pass Databricks partner validation.

- The owner tells one long-running agent what to validate. Coding and validation work is confirmed once, then starts at once.
- Every run goes to a Databricks Sandbox, where the worker is an Omnigent session. The run links to both and comes back as a GitHub pull request with evidence.
- The owner can start many runs and watch them all, by repo or by queue.
- Business and context questions go to Genie One, through the Genie MCP.

## The goal, and what success looks like

The goal is a delightful, intuitive experience that feels like playing a game or running a factory. Success is when:

- the Databricks partner team validates it;
- one owner can go from an ask to a pull request with no dead ends.

## The core tenet of partner validation (owner, 2027-01-02)

**A humane, elegant way of approaching partner validation, while removing the effort on the Databricks side as much as possible.**
This is the goal of the whole validation app. Judge every feature, screen, word and plan against both halves.

- **For the partner:** they bring what they have, say what their product does, talk with what feels like a person
  (`AGENTS.md` §5 rule 20), and then confirm or correct what the app found. The app carries most of the checking, not the
  partner.
- **For Databricks:** the package arrives checked, with cited evidence and the open gaps first, so the partner engineer's
  review is short.

**The direction set the same day, not built yet:** one upload box for every type ("upload anything useful", with a demo and
a diagram recommended where they fit the type, and a file added later is read too). The app reads every file against the type's PWAF items, decides with a
partner engineer's eye what this product really needs, checks its own findings again, and only then asks the partner a short
list of questions to confirm. A yes or a "not needed" from the app is only a proposal that the partner confirms. The demo
script is optional guidance, built from what the partner says the product does. What this changes in the section below is
decided with its plan.

## What we ask of a partner (owner, 2026-12-29)

**This is the direction for what we build next. What the app does today is below.**

- **Only three things are required:** the interview, in which the partner explains what the app does and how;
  the video that shows the integration; and the architecture diagram. Everything else, code and logs too, is
  optional. It only helps us find out more without a person.
- **The partner is believed.** If they say that the app is wrong, it looks again. If it still does not see it,
  their word stands, marked "Partner claims this". What they said is kept. Their word earns half
  the points of an item, whatever the app found (#567).
- **People settle what is disputed:** the partner engineer, when they meet the partner.
- **It is simple.** The agent asks, and the partner does not work through lists. Who completes these things can
  reach a score of about 60, and can start over.

**Today (2026-12-29, #567):** a send needs the partner's description and type, the video and the diagram, and it waits for
checks that run (`can_send` in `backend/codaf/validation/status.py`, `being_read` in `compared.py`). No score, item or answer
stops it: the package names every gap and disagreement with both sides, for the partner engineer. The demo is compared as
soon as it was read. The partner need not answer what the app saw in it, and the package marks each moment that they said
nothing about. The server has the interview (#568), and the screens for it follow: the agent can draft answers to the
questions about what the product does, and only the partner's press stores them. A partner can say that an item is done, but
cannot yet say that a finding is wrong and have the app look again.

## The three tenets

1. **Style.** The look is what gets PartyFact adopted: minimal, Apple-like, postmodern and futuristic, in the Databricks Navy, Oat and Lava themes and brand style. Details: [`frontend/DESIGN.md`](frontend/DESIGN.md).
2. **Function.** Sandboxes, Omnigent sessions, Genie One, the Unity Gateway MCPs and the main agent work as one connected whole.
3. **Security.** A posture that Databricks Apps and the Marketplace will accept: no PATs by default, sign-in through OBO and device code, GitHub tokens in memory only, strict guardrails in every Sandbox, and the owner's token never inside a Sandbox. Rules: `AGENTS.md` §2.

## Non-goals and anti-goals

Non-goals. These are decided:

- a second main agent: Agent Bricks is the only one;
- runs inside the app. A read-only review that only reads code, and never runs or changes it, is not a run (owner, 2026-12-27);
- factories to register: repos come from chat;
- a thread list: one current conversation, with memory in Lakebase, and the runs are the history; starting a fresh one is optional (New conversation), and earlier ones stay read-only;
- per-skill switches: built-in skills are on by default, with one switch for the whole pack;
- the browser terminal: hidden for now, to come back later.

Anti-goals. Any of these is a failure, even if the code works:

- a dead end: an action or error with no next step;
- a status or link the backend has not confirmed;
- clutter, or a label a partner engineer has to look up;
- a security shortcut;
- a guard against a dishonest partner that an honest one pays for (about proof, not security).

## Current priority (2026-12-21)

The owner: "wrap up the function first, and we'll come back to the styling later".

Function comes before Style for now. This is the order of work, not a change to the tenets.

## Future state: one deploy, many users (owner, 2026-12-22)

Today PartyFact is single-user by design: one owner claims the install, and the app governs all
of that person's work. **Build everything for the single user first**, and expand to many users
later. Don't build multi-user features now.

The future shape is one deploy serving many users, each in a sealed single-user context:
- **Your own floor:** a user who signs in gets their own runs, Sandboxes, memory, GitHub
  connection and token.
- **Your own credentials:** a user's workers act only on that user's own Databricks sign-in, so
  Unity Catalog permissions still apply to each person. The app's own service principal never
  works on anyone's behalf.
- **Nothing crosses floors** unless a user explicitly shares it, for example a read-only link to
  a run's summary and evidence. There is never a shared floor where one person's workers run on
  someone else's credentials.
- **Fair use:** each user has their own spend cap and Sandboxes. An admin decides who may use
  the app.

## The rules

[`AGENTS.md`](AGENTS.md) has the invariants (§2) and the workflow (§5).
