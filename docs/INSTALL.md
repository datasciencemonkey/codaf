# Installing PartyFact

PartyFact is a single-user Databricks App. Each engineer installs their own copy, and the
person who installs it is its owner.

## Before you install (workspace admin)

1. **Device code sign-in.** Turn on *Workspace settings → Previews → Device code
   authorization*. "Sign in with secure code" needs it.
2. **Databricks Sandboxes** (Beta) are enabled on the workspace (AWS or Azure).
3. **Models.** The owner can use the Unity Gateway `system.ai` models.
4. **A serverless PRO SQL warehouse** the owner can use. The prompt-injection judge runs on it.
5. **Lakebase.** A Lakebase database bound to the app as a resource. You may need to create it
   first.
6. **Only if needed: the encryption key.** On first start the app's service principal creates
   its own secret scope, `partyfact-<app name>`, and generates a key there. If your workspace
   does not let it create secret scopes, create a secret yourself holding a random key (for
   example 32 random bytes, base64-encoded) and bind it to the app as a **secret resource named
   `codaf-cred-key`** with *Can read*. A bound secret always wins over the app's own scope.
7. **Optional: tracing.** Turn on the Enhanced Unity Gateway preview and set up the unified
   trace table. PartyFact runs without it, with a weaker audit trail.

## Install

- **Marketplace or Labs:** install the listing. It runs from `app.yaml` and needs no
  variables.
- **From the repo:** `databricks bundle deploy` with the root `databricks.yml`. A bundle
  deploy sets the owner and binds the `codaf-cred-key` secret from the scope you name.

## First visit: claim your install

Open the app. You see the claim screen.

- **Claim this install** appears only for the person who created the app. One click binds
  the install to you. There is no transfer, so anyone else sees "Not your install".
- **Locked** means something the app needs is missing. The box "For your workspace admin"
  says what, for example that the app could not create its secret scope and no
  `codaf-cred-key` secret is bound. Fix it and restart the app. Nothing opens while it is
  locked.
- **Locked because the key changed** means the app found a different encryption key from the
  one that sealed its data (a secret was replaced, or the `codaf-cred-key` binding changed).
  Put the original key back and restart. The screen says how to accept the loss instead.

## Sign in with secure code

Runs start in Databricks Sandboxes under your own sign-in, not the app's browser session.
Press **Sign in with secure code** in the header:

1. Open the link the app shows and enter the code.
2. Approve, then paste the confirmation code Databricks shows you back into the app.

The sign-in lasts 24 hours. After that the header says **Sign in again**. If the button says
device code sign-in isn't enabled, ask your admin for step 1 above.

## Connect GitHub

Press **Connect GitHub** in Settings and approve the code on GitHub. The token stays in the
app's memory only, so you connect again after the app restarts. This needs a GitHub OAuth app
with Device Flow turned on; a bundle deploy passes its client ID in the `github_client_id`
variable. Without one the button says GitHub isn't configured.

## Cutting a release (repo owner)

A listing installs from a git tag, and the tag has to carry the built frontend. The
**Release** GitHub Actions workflow makes it:

1. Pick the commit on `main` and a new version, such as `1.0.0`.
2. Either run **Actions → Release → Run workflow** on that commit with the version, or push a
   tag `v1.0.0` on it.
3. The workflow runs the full CI, builds `frontend/dist/`, commits it on a new branch
   `release/1.0.0`, runs the Marketplace audit on that commit's whole tree, then pushes the
   branch and the tag `release-1.0.0`. It refuses to reuse a version.
4. Point the listing at `release-1.0.0`, never at `v1.0.0`: only the release tag carries the
   built frontend.
