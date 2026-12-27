# Product

<!-- impeccable:product-schema 1 -->

Source of truth for every fact below: `docs/superpowers/specs/2026-12-18-partyfact-design.md` (PartyFact v1, merged in PR #135). Where this file and the spec disagree, the spec wins.

## Platform

web

## Users

**Primary:** a partner engineer at a Databricks partner (ISV or SI). They have just installed PartyFact into their own Databricks workspace, alone, at a desk, and are already signed in to the workspace. Their job is to get a connector, MCP server, built-on product or Delta Share through Databricks partner validation.

**Secondary:** Databricks Partner Engineering (PE), who hand the app to partners and deploy the first pilot installs.

One install per engineer. The installer is the owner; anyone else who opens the app sees "Not your install".

## Product Purpose

PartyFact is a partner validation factory app. The partner engineer chats with one main agent about what they want validated or built. The agent dispatches the work to coding agents (Claude Code, Codex) that run in ephemeral Databricks Sandboxes, and reports back with a pull request, an evidence pack and a trace link.

Why it exists: partner validation cycles take months. The biggest blockers are "waiting on partner" (28–29 % of the time), missing User-Agent strings and PAT-only auth.

The v1 loop: sign in with secure code → chat with the agent → approve a run → the run executes in a guarded Sandbox → results shown.

## Positioning

The official Databricks factory stack is Omnigent + Sandbox + Unity Gateway + Agent Bricks. PartyFact is the partner validation factory built on that stack, not a generic competitor to managed Omnigent.

The name: anybody can run software factories in Databricks; this is the Partner Factory, so PartyFact.

What a neighbouring product cannot truthfully copy:
- It runs inside the partner's own workspace, as the partner engineer, with the reach they have on their laptop.
- No PAT, no custom OAuth app, no service principal. One "Sign in with secure code" a day.
- It ships preloaded with the partner skills and checks that Databricks partner validation needs.
- Each validation run returns an evidence pack named to PE's PIRR file conventions.

## Operating Context

- Runs as one Databricks App: a React SPA plus FastAPI, with the main agent embedded in the same app.
- Every visitor is already authenticated by the Databricks Apps proxy. There is no anonymous public visitor.
- Four validation tracks: Connected ISV (PIRR), MCPM, Built-On, Delta Sharing (PWAF).
- Partner skills come from the Partner AI Dev-Kit (18 Agent Skills plus the `validate_pwaf` tool). Skills can be added any time without a redeploy.
- The app is one screen, the Floor (#249): the runs as bays, Needs you (approvals), Shipped, the agent panel (one chat input, the Agent Bricks main agent, #257), Connections and the Agent sheet. The old workstation views (Attention Queue, Chat, Factories & Runs, Settings) are retired. The Browser Terminal is behind a flag, off on every target.
- Distribution: a Databricks Labs project first; a Marketplace app if the Marketplace PM approves.

## Capabilities and Constraints

Confirmed:
- Workers: one ephemeral Sandbox per run attempt, named `pf-run-<run_id>`, persistence off, deleted when the run ends; a reaper sweeps orphans every 15 minutes.
- Guardrails: locked managed hooks; the `pf-guard` destructive-action hook with an app self-protection set; an `ai_decide` prompt-injection judge (blocks at 0.9 or above, flags 0.8 to 0.9 without blocking); sudo and root/docker group removal before the agent starts, with a preflight check; Unity Gateway tracing. Hooks are defense-in-depth, not a security boundary; the spec says so plainly and the product must too.
- Sandbox tokens cannot call PartyFact's own API (401).
- Secure-code sign-in is a two-code device flow, valid for 24 hours. No token ever reaches the browser.
- A run cannot skip the Gate: the agent only drafts; the owner approves in the UI.
- Verified platform numbers: Sandbox create → RUNNING ≈ 1 s; `ai_decide` 1.6–1.8 s per call warm; 24 h Sandbox runtime cap.

Technical constraints on the frontend:
- Strict CSP: `script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'self'; connect-src 'self' wss:`. No remote fonts, scripts, images or video: a video plays only from this app (#375).
- Marketplace build-to rules: no prebuilt binaries, no runtime installs in the app container, public-registry lockfiles only.
- Stack already in the repo: React 19, TypeScript, Vite, GSAP 3.15, three.js r187, `@fontsource` self-hosted fonts. GSAP and three.js load lazily and stay out of the main entry.
- Every UI change needs real Chrome screenshots: desktop and 390×844, light and dark.
- v1 runs require the secure-code sign-in. v1 supports public repos only. In v1 a hook denial is final for the run.

Undecided (spec §16): Marketplace approval of the secure-code login (O1); whether an OBO token can create Sandboxes (O2).

## Brand Commitments

- Product name: **PartyFact**. The repo and the Python package keep the `codaf` name until a rename issue lands.
- The button label "Sign in with secure code" and the sign-in strings in spec §6.2 are fixed copy.
- Owner decision, 2026-12-19: the pages use the Databricks brand colours (Navy, Oat, Lava, with the brand green, blue and yellow) and the DM Sans typeface.
- Owner decisions, 2026-12-18: the app leads with a homepage that explains what the app does, followed by a separate Launch page for the agent; the look is new ("neomodern", very stylish) and the workstation is re-skinned to match in a later piece of work; animations are code-first (SVG, GSAP, three.js) with named slots where Rive files can be dropped in later.

## Evidence on Hand

- The spec's live-verified facts on workspace `9cefok` (listed under Capabilities).
- The 28–29 % "waiting on partner" figure (spec §1).
- The run flow (spec §14) and the secure-code UI states (spec §6.2).
- No customer names, testimonials, logos, pricing or benchmark claims exist. Do not invent any.
- No Rive (`.riv`) files, illustrations or product photography exist.

## Product Principles

1. Least friction: install, open, press one button to sign in, start chatting.
2. Truthful status: the UI never shows a state the backend has not confirmed.
3. The owner approves; the agent drafts. Nothing the agent writes grants approval.
4. Say the limits plainly: guardrails are defense-in-depth, and the page says what they do not cover.
5. Everything stays in the partner's workspace.

## Accessibility & Inclusion

- WCAG AA contrast in both light and dark themes (the repo already enforces 4.5:1 on accent text).
- `prefers-reduced-motion` is honoured: motion degrades to an instant state change.
- WebGL is optional: every 3D scene has an SVG fallback.
