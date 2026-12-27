"""Server-built plan hand-off section (#106).

CoDAF never writes drafted tickets to GitHub. After a ``draft_tickets`` call validated, the
final planner card ends with a ``Next step`` section built here, never by the model: per ticket a
prefilled GitHub ``issues/new`` link (from the factory's validated repo only) and the canonical
Markdown body to copy. To run a ticket, the owner asks for it in chat and approves the proposal
in Needs you; there is no sync button since #257 (the Floor has no issue sync). Every id carries
the server-reserved ``handoff-`` prefix.
"""

from __future__ import annotations

from typing import Any

from codaf.a2ui.engine import is_allowed_open_url
from codaf.agentbricks.cards import HANDOFF_ID_PREFIX
from codaf.github.links import MAX_PREFILLED_URL_CHARS, trusted_new_issue_url

FILE_ON_GITHUB_LABEL = "File on GitHub ↗"


def _file_link(
    *,
    repo: str | None,
    title: str,
    body: str,
    github_host: str,
    workspace_host: str,
) -> tuple[str | None, str | None]:
    """(prefilled link or None, note shown above the body or None) for one ticket."""
    full = trusted_new_issue_url(repo, title=title, body=body, host=github_host)
    if full is None:
        return None, (
            "This factory has no valid owner/name repository, so there is no link: "
            "paste the body below into a new issue."
        )
    if not is_allowed_open_url(full, workspace_host=workspace_host):
        return None, f"Open a new issue in {repo} on {github_host} and paste the body below."
    if len(full) <= MAX_PREFILLED_URL_CHARS:
        return full, None
    title_only = trusted_new_issue_url(repo, title=title, host=github_host)
    if title_only is not None and len(title_only) <= MAX_PREFILLED_URL_CHARS:
        return title_only, (
            "This body is too long for a prefilled link, so GitHub opens with the title only: "
            "paste the body below."
        )
    return None, "This ticket is too long for a prefilled link: paste the body below."


def _subtitle(draft: dict[str, Any]) -> str | None:
    paths = list(draft.get("declared_paths") or [])
    deps = [int(d) for d in draft.get("depends_on") or []]
    parts: list[str] = []
    if paths:
        parts.append(f"{len(paths)} path" if len(paths) == 1 else f"{len(paths)} paths")
    if deps:
        parts.append("depends on " + ", ".join(f"#{d}" for d in deps))
    return " · ".join(parts) or None


def build_plan_handoff_blocks(
    *,
    repo: str | None,
    drafts: list[dict[str, Any]],
    github_host: str,
    workspace_host: str,
) -> list[dict[str, Any]]:
    """One top-level `handoff-section` Column to append at the bottom of the planner card."""
    tickets: list[dict[str, Any]] = []
    linked = 0
    for idx, draft in enumerate(drafts, start=1):
        title = str(draft.get("title") or f"Ticket {idx}")
        body = str(draft.get("body") or "")
        url, note = _file_link(
            repo=repo,
            title=title,
            body=body,
            github_host=github_host,
            workspace_host=workspace_host,
        )
        children: list[dict[str, Any]] = []
        if url is not None:
            linked += 1
            children.append(
                {
                    "id": f"{HANDOFF_ID_PREFIX}actions-{idx}",
                    "component": "Row",
                    "props": {},
                    "children": [
                        {
                            "id": f"{HANDOFF_ID_PREFIX}file-{idx}",
                            "component": "Button",
                            "props": {
                                "label": FILE_ON_GITHUB_LABEL,
                                "onClick": {"@call": "openUrl", "url": url},
                            },
                        }
                    ],
                }
            )
        if note is not None:
            children.append(
                {
                    "id": f"{HANDOFF_ID_PREFIX}note-{idx}",
                    "component": "Text",
                    "props": {"text": note},
                }
            )
        children.append(
            {
                "id": f"{HANDOFF_ID_PREFIX}body-{idx}",
                "component": "CodeBlock",
                "props": {"code": body, "language": "markdown"},
            }
        )
        card_props: dict[str, Any] = {"title": f"{idx}. {title}"}
        subtitle = _subtitle(draft)
        if subtitle:
            card_props["subtitle"] = subtitle
        tickets.append(
            {
                "id": f"{HANDOFF_ID_PREFIX}ticket-{idx}",
                "component": "Card",
                "props": card_props,
                "children": children,
            }
        )

    how_to_file = (
        f"Use **{FILE_ON_GITHUB_LABEL}** to open each one on `{repo}` with its title and body "
        "prefilled"
        if linked
        else "Copy each body below into a new issue on the factory's repository"
    )
    # No angle-bracket placeholder: A2UI Markdown refuses anything that looks like raw HTML
    ask = f"validate {repo}:" if linked else "validate owner/name:"
    intro = (
        "### Next step: file these tickets on GitHub\n"
        "CoDAF drafted these tickets without writing to GitHub. "
        f"{how_to_file}. To run one now, ask in chat (`{ask}` and the ticket's ask) and "
        "approve the proposal in Needs you."
    )
    return [
        {
            "id": f"{HANDOFF_ID_PREFIX}section",
            "component": "Column",
            "props": {},
            "children": [
                {
                    "id": f"{HANDOFF_ID_PREFIX}intro",
                    "component": "Markdown",
                    "props": {"text": intro},
                },
                *tickets,
            ],
        }
    ]
