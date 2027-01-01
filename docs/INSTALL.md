# Installing PartyFact

PartyFact helps a partner engineer prepare for Databricks partner validation: showing that a
product works with Databricks. A Databricks partner engineer makes the final decision.

It is a Databricks App for one person. If you install it from Marketplace, you need only
[part 1](#part-1-install-from-marketplace). [Part 2](#part-2-developer-mode) is for developers who
deploy from this repository and also want the coding features.

## Part 1: Install from Marketplace

You describe your integration, upload a demo and a diagram, and the app compares them with the
checklist for your partner type. The result is a package for your own outbox volume.
[How a validation goes](#how-a-validation-goes) has the steps.

### Who should install it

**The person who will use it.** Only the person who created the app can claim it, and after that
only they can open it. There is no transfer. If an admin installs it for you, the admin becomes the
only one who can claim it. A service principal cannot claim it at all.

If several people need PartyFact, each installs their own copy.

### What to have ready

For your validation:

- **A demo recording:** a screen recording of your product working with Databricks, from sign-in
  to result. mp4, mov or webm, at most 24 MB for each clip.
- **An architecture diagram:** one picture of how your product connects to Databricks, with each
  service, how it signs in and where data goes. png, jpeg or pdf, at most 20 MB.

They take the longest to make. You also need two Unity Catalog volumes: one that keeps your files
private, and an outbox for the package. The app shows you the exact statements to create them.

For the install (ask your workspace admin if you can't do these yourself):

1. **A Lakebase database** added to the app as a resource, with permission to connect and create.
   The app keeps its records there. Without it the app stays locked. Use a **new, empty database
   for each install**, a reinstall too: an install can't use a database that another one used.
2. **Access to models.** You can use the `system.ai` models through Unity Gateway.
3. **Only if needed: an encryption key.** On first start the app creates a secret scope named
   `partyfact-<app name>` and puts a key in it. If your workspace does not let the app create secret
   scopes, store 32 random bytes, base64-encoded, as a secret and add it to the app as a **secret
   resource named `codaf-cred-key`** with *Can read*. A key you add this way is used first.

### What it asks permission for, and why

The app acts as you when it answers you. It requests these permissions, listed under
`user_api_scopes` in `databricks.yml`:

| Permission | Why |
| --- | --- |
| `ai-gateway` | Runs the agent's models and reaches Genie One through Unity Gateway |
| `genie` | Asks Genie One your questions |
| `files` | Stores your files in your private volume, plays them back, writes the package to your outbox, and gives you a copy of it to download |
| `sql` | Searches your logs for your product's User-Agent. For OpenSharing, also reads your shares, recipients and grants from `system.information_schema`. Both on a SQL warehouse that is already running |
| `sandbox` | Not used by the validation app. There for developer mode |
| `workspace.workspace` | Not used by the validation app. There for developer mode |

The list covers both parts of this guide because they are one package. A permission never gives the
app more access than you have.

The app also has its own identity, a service principal. It uses that to keep its records in
Lakebase, to look up who created the app, and to create and read its encryption key.

### Install and claim it

1. Install the listing. There are no settings to fill in.
2. Add the Lakebase database to the app, then restart the app. In the database's compute settings,
   set **Scale to zero** to 5 minutes. The default is a day. The app sends nothing while nobody uses
   it, so the database can sleep, and it wakes up by itself with the next click. Only when its
   background checks fail with a fault that never clears does it still connect, once an hour. The
   setting exists only for Lakebase Autoscaling databases of up to 32 CU.
3. Open the app and press **Claim this install**. You are now its only owner.
4. Press **Open PartyFact**.

If you see something else:

- **Not your install:** you did not create this app, or someone already claimed it. Install your
  own copy.
- **This install can't be claimed yet:** something the app needs is missing. The box under it
  says who can fix it and how. It is headed "For your workspace admin", or "For the person who will
  use PartyFact" when that person has to install their own copy. Nobody can open the app until then.
- **PartyFact is locked:** the encryption key is missing or changed. Put the original key back and
  restart. If the key is gone for good, "Details for support" in the box says how to accept the loss.
- **This database belongs to another PartyFact install** (the first line under "This install can't
  be claimed yet"): the box says how to give the app a new, empty one. The other install's data is
  not touched.
- **No PartyFact screen at all:** the app may not have started. If it can't reach its database, only
  the app's log says so. Open the app in Databricks and read its log.

### Upgrade, reinstall or delete it

- **Upgrade:** the app keeps its records. If the new version can't start, Databricks keeps the old
  one running, as long as **Zero-downtime deployments** is on under *Settings → Compute*. New apps
  have it on. A new version that starts but is locked does replace the old one: its screen says
  what to fix.
- **Delete:** a new install can't open what this one saved: your validations, their results and
  your conversation. Send what you need first. The database itself stays until someone deletes it,
  and so do the files in your two volumes and any package in your outbox.
- **Reinstall:** give the new app a new, empty database and a new name. An app with the old name
  looks for the old app's encryption key, which it may not be allowed to read. Then claim it and
  start again: upload your files once more.
- **Go on with the old records instead:** only if you claimed the old app, and it is deleted. Install
  the new app under the **old name** and add the old database. It starts locked. Then two things are
  needed, in any order, and a restart:
  1. In that database, someone allowed to change both roles runs
     `REASSIGN OWNED BY "<old role>" TO "<app role>"`. The roles are the service principals of the
     old and the new app. `ALTER SCHEMA` alone is not enough: the tables need the new owner too.
  2. A workspace admin gives the new app's service principal *Can read* on the old encryption key,
     in the secret scope `partyfact-<app name>`. If you had added your own key as `codaf-cred-key`,
     add the same one again.

### How a validation goes

Databricks reviews your product against the
[Partner Well Architected Framework (PWAF)](https://isvpartners.databricks.com/docs/intro/intro), so
it should follow it. The app's checklist covers the main public requirements, not all of it. Say what
your product does at the start, and the app tells you what to record before you make the demo.

1. **Describe** what the integration should do, in your own words.
2. **Upload** the demo and the diagram. The app checks each file, then reads the demo and compares it
   with the checklist. You do not have to confirm what it saw there. The package says of each such
   moment that you did not say anything about it.
3. **Confirm your partner type**, if you have not yet. The app needs it to know what to compare your
   files with. It goes one item at a time: a short demo takes a minute or two; more items and longer
   clips take longer.
4. **Add more only if you want to.** The description, the demo and the diagram are enough. What
   you say about an item earns half its points, and another clip or file that shows it earns all.
   Your public code and your logs can raise the score too, and you do not need them. **Check again**
   looks at everything that is not settled.
5. **Review and send.** You read exactly what the package holds and approve it. No open item and no
   score stops you: your partner engineer goes through them with you. Only then does the
   app write it to your outbox. If anything changes after that, it asks you to approve again.
6. **Hand it to Databricks.** The package is in your own workspace, and the app does not tell
   Databricks. Press **Download the package**. You get the file that you approved: if the one in
   your outbox was changed since, the app refuses and says so. Give it to your Databricks partner
   contact, often your partner engineer, with the message on the page. The message has the file's
   fingerprint (SHA-256) and the command that checks it: `shasum -a 256 validation-package.zip` on
   a Mac or Linux, `Get-FileHash validation-package.zip` in PowerShell on Windows. Safari
   may unpack a zip by itself: turn off *Open "safe" files after downloading* in its settings
   first. Delete an older download too, or the new one is saved as `validation-package (1).zip`.
   Then press **I told them**, and the app stops reminding you. That is only your own note, and
   you can take it back.

Checks run in the background, so you can close the page. They use your Databricks sign-in: if it
expires, they pause until you open the app again. A log search with no rows yet looks again every
hour, for a day. When nothing is waiting, the app does nothing.

### Where your files and messages stay

- **Your recording and diagram** are stored in your private volume. The parts that a check needs
  go to models through your workspace's Unity Gateway. They leave your private volume for the
  outbox only in a package you approved. Code never goes into a package.
- **Your conversation with the agent** is stored in the app's Lakebase database, in your workspace.
- **Your questions** go to models and Genie One through your workspace's Unity Gateway, with your own
  access.
- **Your Databricks sign-in** is never stored. The app uses the one that comes with
  each request and keeps it in memory only.

## Part 2: Developer mode

Developer mode adds the coding features: runs in Databricks Sandboxes, GitHub pull requests and
background sign-in. It is off in every Marketplace install and can't be turned on there: the app
refuses to start with developer mode on in a Marketplace build. To use it, deploy from this
repository to the `dev` target.

### Before you deploy

You need the models from part 1, and also:

1. **Databricks Sandboxes** (Beta) turned on in the workspace (AWS or Azure). Every run uses one.
2. **Device code sign-in** turned on under *Workspace settings → Previews → Device code
   authorization*. Runs need it.
3. **A serverless PRO SQL warehouse** you can use. The prompt-injection check runs on it.
4. **A Lakebase project.** The bundle connects the app to the database named by
   `lakebase_project_id`, `lakebase_branch_id` and `lakebase_database_id`.
5. **An encryption key secret.** The bundle connects the secret named by `cred_key_secret_scope` and
   `cred_key_secret_key`, so create it first: 32 random bytes, base64-encoded.
6. **A GitHub OAuth app** with Device Flow turned on. Pass its client ID as `github_client_id`. Runs
   wait until GitHub is connected.
7. **Optional: tracing.** Turn on the Enhanced Unity Gateway preview and set up the unified trace
   table. Runs work without it, with a weaker audit trail.

### Deploy

Build the screens first, because `frontend/dist/` is not in the repository:

```bash
(cd frontend && npm ci && npm run build)
databricks bundle deploy -t dev --var github_client_id=<client ID>
databricks bundle run codaf_app -t dev
```

The `dev` target in `databricks.yml` is the one place developer mode is on (`developer_mode: "true"`,
together with `build_variant: dev`). Without `-t dev` you deploy the validation app.

A bundle deploy makes you the owner, so there is nothing to claim. The top bar gains a
**Validation / Developer** switch. The steps below are in the Developer view.

### Sign in with a code

Runs keep going in the background under your own sign-in, which is separate from your browser
session. Press **Databricks / GitHub** in the top bar to open Connections, then **Sign in with a
code**:

1. Open the link the app shows and enter the code.
2. Approve, then paste the confirmation code Databricks shows you back into the app.

It lasts 24 hours. After that the button says **Sign in again**. The app stores this sign-in
encrypted in its Lakebase database.

### Connect GitHub

In **Connections**, press **Connect GitHub** and approve the code on GitHub. The token stays in the
app's memory only, so connect again after the app restarts. If it says GitHub isn't set up on this
install, the deploy had no `github_client_id`.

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
