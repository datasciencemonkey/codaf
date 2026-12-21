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

## The three tenets

1. **Style.** The look is what gets PartyFact adopted: minimal, Apple-like, postmodern and futuristic, in the Databricks Navy, Oat and Lava themes and brand style. Details: [`frontend/DESIGN.md`](frontend/DESIGN.md).
2. **Function.** Sandboxes, Omnigent sessions, Genie One, the Unity Gateway MCPs and the main agent work as one connected whole.
3. **Security.** A posture that Databricks Apps and the Marketplace will accept: no PATs by default, sign-in through OBO and device code, GitHub tokens in memory only, strict guardrails in every Sandbox, and the owner's token never inside a Sandbox. Rules: `AGENTS.md` §2.

## Non-goals and anti-goals

Non-goals. These are decided:

- a second main agent: Agent Bricks is the only one;
- runs inside the app;
- factories to register: repos come from chat;
- a thread list: one current conversation, with memory in Lakebase, and the runs are the history; starting a fresh one is optional (New conversation), and earlier ones stay read-only;
- per-skill switches: built-in skills are on by default, with one switch for the whole pack;
- the browser terminal: hidden for now, to come back later.

Anti-goals. Any of these is a failure, even if the code works:

- a dead end: an action or error with no next step;
- a status or link the backend has not confirmed;
- clutter, or a label a partner engineer has to look up;
- a security shortcut.

## Current priority (2026-12-21)

The owner: "wrap up the function first, and we'll come back to the styling later".

Function comes before Style for now. This is the order of work, not a change to the tenets.

## The rules

[`AGENTS.md`](AGENTS.md) has the invariants (§2) and the workflow (§5).
