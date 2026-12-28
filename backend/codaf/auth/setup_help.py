"""What a person reads when a fresh install is not ready (#368).

One :class:`SetupHelp` per state that can lock an install: what is wrong, who can fix it, and what
to do in the Databricks screens. The claim screen shows it, and folds the technical ``reason``
under "Details for support". Words only: no check, status or permission depends on anything here,
and nothing here holds a secret, a sign-in name or a path.

The screen names (Settings > Resources, Share, Overview) are those of the public Databricks Apps
documentation of December 2026.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

APP_MANAGER = (
    "Someone who can manage this app in Databricks: the person who installed it, or a workspace "
    "admin."
)
WORKSPACE_ADMIN = "A workspace admin."
FUTURE_OWNER = "The person who will use PartyFact."
# The heading of the box with the steps. It follows `who`; docs/INSTALL.md names both.
_ADMIN_HEADING = "For your workspace admin"
_HEADINGS = {FUTURE_OWNER: "For the person who will use PartyFact"}

_RESTART = "On the app's Overview page in Databricks, select Stop, then Start."
# Whom a stuck partner contacts is the owner's decision to make: change it here only.
_GET_HELP = (
    "send the text under Details for support to your Databricks partner contact, "
    "often your partner engineer."
)
_STILL_LOCKED = f"If this screen comes back, {_GET_HELP}"
_SHARE = (
    "On the app's Overview page in Databricks, select Share. Add the app's own service principal "
    "(it is usually named after the app) with CAN USE, then save."
)
_KEY_RESOURCE = "codaf-cred-key"  # typed by the admin exactly as written; same name in cred_key.py
_OWNER_VARIABLE = (
    "Set CODAF_OWNER_USER in the deployment to fix the owner without the claim step."
)


@dataclass(frozen=True, slots=True)
class SetupHelp:
    problem: str
    who: str
    steps: tuple[str, ...]
    title: str = "This install can't be claimed yet"
    # Shown in developer mode only, in its own line
    developer: str | None = None

    def view(self, *, developer_mode: bool) -> dict[str, Any]:
        return {
            "title": self.title,
            "heading": _HEADINGS.get(self.who, _ADMIN_HEADING),
            "problem": self.problem,
            "who": self.who,
            "steps": list(self.steps),
            "developer": self.developer if developer_mode else None,
        }


UNKNOWN = SetupHelp(
    problem="Something PartyFact needs is not set up, so it stays locked.",
    who=APP_MANAGER,
    steps=(_RESTART, _STILL_LOCKED),
)

# --- The database -------------------------------------------------------------------------------

_DATABASE_MANAGER = (
    "Someone who can manage both this app and a Lakebase project: the person who installed the "
    "app, or a workspace admin."
)
NO_DATABASE = SetupHelp(
    problem=(
        "PartyFact has no database. It needs one to keep your records and to remember who "
        "claimed it."
    ),
    who=_DATABASE_MANAGER,
    steps=(
        "Open this app in Databricks and go to Settings > Resources.",
        "Select + Add resource and choose Lakebase database (the menu may just say Database). "
        "Choose a project, branch and database, and the permission Can connect and create. Then "
        "save.",
        _RESTART,
    ),
    developer=_OWNER_VARIABLE,
)
DATABASE_OF_ANOTHER_INSTALL = SetupHelp(
    problem=(
        "This database belongs to another PartyFact install, perhaps an earlier one that was "
        "deleted. Each install needs its own. PartyFact changed nothing in it."
    ),
    who=_DATABASE_MANAGER,
    steps=(
        "Choose a new, empty database, or create one in a Lakebase project.",
        "Open this app in Databricks and go to Settings > Resources. Change the Lakebase database "
        "to the new one, with the permission Can connect and create. Then save.",
        _RESTART,
    ),
)
# There is no screen in this state: the app stops at boot, and only its log can say why.
DATABASE_UNREACHABLE_LOG = (
    "PartyFact could not start because it could not use its Lakebase database. Someone who can "
    "manage this app and the database can fix it: in Databricks, check that the Lakebase project "
    "still exists and is running, and that the app's Settings > Resources page lists a Lakebase "
    "database with Can connect and create. Then select Stop and Start on the app's Overview page."
)

# --- The encryption key -------------------------------------------------------------------------

NOT_IDENTIFIED = SetupHelp(
    problem=(
        "PartyFact did not get the app name and sign-in that Databricks gives every app when it "
        "starts, so it cannot finish setting up."
    ),
    who=APP_MANAGER,
    steps=(_RESTART, _STILL_LOCKED),
    developer=(
        "Outside Databricks Apps, set CODAF_CRED_KEY and CODAF_OWNER_USER, or turn on "
        "CODAF_DEV_MODE."
    ),
)
KEY_LOOKUP_FAILED = SetupHelp(
    problem=(
        "PartyFact could not read its own app settings in Databricks, so it does not know which "
        "encryption key to use."
    ),
    who=APP_MANAGER,
    steps=(_RESTART, f"If this screen comes back, do this too. {_SHARE}", _RESTART),
)
KEY_RESOURCE_UNREADABLE = SetupHelp(
    problem=(
        "An encryption key was added to this app, but PartyFact cannot read it. It may lack "
        "permission, or the secret may be missing or empty."
    ),
    who="A workspace admin, or the person who created the secret.",
    steps=(
        f"Open this app in Databricks and go to Settings > Resources. Find {_KEY_RESOURCE}.",
        "Check that it points to the right secret, that the secret still exists and is not empty, "
        "and that the permission is Can read. Then save.",
        _RESTART,
    ),
)
KEY_NOT_READABLE = SetupHelp(
    problem=(
        "PartyFact has an encryption key but cannot read it. It will not make a new one, because "
        "that would make its saved data unreadable."
    ),
    who=WORKSPACE_ADMIN,
    steps=(
        _RESTART,
        "If this screen comes back, go to the app's Settings > Resources and select + Add "
        "resource > Secret. Choose the secret scope and key named under Details for support, with "
        f"Can read. Keep the suggested resource key; do not name it {_KEY_RESOURCE}. Then save.",
        _RESTART,
    ),
)
KEY_MALFORMED = SetupHelp(
    problem=(
        "The secret that should hold PartyFact's encryption key holds something else. PartyFact "
        "never overwrites it, because that could make saved data unreadable."
    ),
    who=WORKSPACE_ADMIN,
    steps=(
        "If someone changed the secret named under Details for support, put the original value "
        "back.",
        "Only if nobody has ever used this install, delete that secret instead. PartyFact makes a "
        "new key when it starts.",
        _RESTART,
    ),
)
KEY_NOT_CREATED = SetupHelp(
    problem=(
        "PartyFact needs an encryption key to protect what it saves, and this workspace did not "
        "let it create one."
    ),
    who=WORKSPACE_ADMIN,
    steps=(
        "Create a secret that holds 32 random bytes, base64-encoded. With the Databricks CLI, use "
        "databricks secrets create-scope, then databricks secrets put-secret.",
        "Open this app in Databricks, go to Settings > Resources and select + Add resource > "
        f"Secret. Choose that secret with Can read, and enter {_KEY_RESOURCE} as the resource "
        "key. Then save.",
        _RESTART,
    ),
)
KEY_NOT_READ_BACK = SetupHelp(
    problem="PartyFact created its encryption key, but could not read it back to check it.",
    who=APP_MANAGER,
    steps=(_RESTART, _STILL_LOCKED),
)
KEY_CHANGED = SetupHelp(
    title="PartyFact is locked",
    problem=(
        "The encryption key is missing, or is not the one that protected this install's saved "
        "data. PartyFact stays locked so that data is not lost."
    ),
    who="A workspace admin, or whoever last changed the key.",
    steps=(
        f"Open this app in Databricks and go to Settings > Resources. If {_KEY_RESOURCE} was "
        "added, changed or removed, undo that. If the secret itself was changed, put the "
        "original value back.",
        _RESTART,
        f"Do not try other keys. If the original key is gone for good, {_GET_HELP}",
    ),
    developer=(
        "Accepting the loss also means the owner signs in with a code again, and pending "
        "approvals are proposed again."
    ),
)

# --- Who installed it ---------------------------------------------------------------------------

_CREATOR_PROBLEM = (
    "PartyFact could not find out from Databricks who created this app, and only that person can "
    "claim it."
)
CREATOR_UNKNOWN = SetupHelp(
    problem=_CREATOR_PROBLEM,
    who=APP_MANAGER,
    steps=("Wait a few minutes.", _RESTART, _STILL_LOCKED),
    developer=_OWNER_VARIABLE,
)
CREATOR_FORBIDDEN = SetupHelp(
    problem=(
        "PartyFact is not allowed to look up who created this app, and only that person can "
        "claim it."
    ),
    who=APP_MANAGER,
    steps=(_SHARE, _RESTART),
    developer=_OWNER_VARIABLE,
)
_INSTALL_YOUR_OWN = (
    "Sign in to Databricks as yourself, open the PartyFact listing in Marketplace and install it. "
    "If you are not allowed to, ask a workspace admin for permission to install it yourself: "
    "whoever installs it is the only one who can claim it."
)
CREATOR_NOT_A_PERSON = SetupHelp(
    problem=(
        "This app was installed by a service principal, an account for automation. Only the "
        "installer can claim PartyFact, and a service principal cannot sign in to do it."
    ),
    who=FUTURE_OWNER,
    steps=(_INSTALL_YOUR_OWN, "Then ask a workspace admin to delete this copy."),
    developer=_OWNER_VARIABLE,
)
CREATOR_MISSING = SetupHelp(
    problem=(
        "Databricks does not list a person as the creator of this app, and only that person could "
        "claim it."
    ),
    who=FUTURE_OWNER,
    steps=(_INSTALL_YOUR_OWN, "Then ask a workspace admin to delete this copy."),
    developer=_OWNER_VARIABLE,
)
