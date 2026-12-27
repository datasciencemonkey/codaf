"""Assemble a run's evidence pack from its head tree (issue #181).

Inputs the app trusts: the run id, repo, base sha and PR link (worker- and GitHub-written) and the
track's template. Inputs it does not: everything read from the tree (file names, the build
report, User-Agent lines, the names ``validate_pwaf`` puts in its hard-coded-value detail). Those
are escaped in the overview's Markdown and never interpreted.
"""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from codaf.evidence.templates import (
    MEDIA_TYPES,
    TEMPLATES,
    EvidenceKind,
    EvidenceTemplate,
    evidence_file_names,
)
from codaf.evidence.url_scan import scan_workspace_urls, url_scan_check
from codaf.evidence.user_agent import clean_text, user_agent_proof
from codaf.evidence.validate import PWAF_SOURCE, run_validate_pwaf
from codaf.skills.partner import Track
from codaf.source_tree.tree import HeadTree

MAX_BUILD_REPORT_BYTES = 256 * 1024
EVENT_VERSION = 1


@dataclass(frozen=True, slots=True)
class EvidenceFile:
    name: str
    kind: EvidenceKind
    data: bytes

    @property
    def media_type(self) -> str:
        return MEDIA_TYPES[self.kind]


@dataclass(frozen=True, slots=True)
class EvidencePack:
    template: EvidenceTemplate
    files: tuple[EvidenceFile, ...]
    summary: dict[str, Any]

    def event_data(self) -> dict[str, Any]:
        """The ``evidence_pack`` event: the summary and the file list with sha256s, plus
        ``contents`` (base64, same order), which the worker stores in a separate
        ``evidence_files`` event so lists and event tails never carry the bytes."""
        return {
            **self.summary,
            "status": "built",
            "files": [
                {
                    "name": f.name,
                    "kind": f.kind.value,
                    "media_type": f.media_type,
                    "size": len(f.data),
                    "sha256": hashlib.sha256(f.data).hexdigest(),
                }
                for f in self.files
            ],
            "contents": [base64.b64encode(f.data).decode("ascii") for f in self.files],
        }


def _md_cell(text: object) -> str:
    """Untrusted text inside a Markdown table cell: one line, no markup that can escape."""
    cleaned = clean_text(str(text), 300)
    for ch, rep in (("\\", "\\\\"), ("|", "\\|"), ("`", "'"), ("<", "&lt;"), (">", "&gt;"),
                    ("[", "\\["), ("]", "\\]"), ("*", "\\*"), ("_", "\\_")):
        cleaned = cleaned.replace(ch, rep)
    return cleaned


def _fence(text: str) -> str:
    """A code fence longer than any backtick run in ``text``, so the text cannot close it."""
    ticks = 3
    while "`" * ticks in text:
        ticks += 1
    return "`" * ticks


def _find_build_report(root: Path) -> Path | None:
    candidates = sorted(
        (p for p in root.rglob("build_report.md") if p.is_file() and not p.is_symlink()),
        key=lambda p: (len(p.relative_to(root).parts), p.as_posix()),
    )
    return candidates[0] if candidates else None


def _user_agent_md(title: str, proof: dict[str, Any]) -> bytes:
    lines = [f"# User-Agent proof: {title}", ""]
    if not proof["found"]:
        lines.append("No User-Agent telemetry was found in the published commit.")
    else:
        lines.append(
            f"{proof['hits_total']} line(s) set a User-Agent (showing {len(proof['hits'])}). "
            "Repo content, shown as text."
        )
        for hit in proof["hits"]:
            body = hit["text"]
            fence = _fence(body)
            lines += ["", f"`{_md_cell(hit['path'])}:{hit['line']}`", "", fence, body, fence]
    return ("\n".join(lines) + "\n").encode()


def _overview_md(
    *,
    template: EvidenceTemplate,
    names: dict[EvidenceKind, str],
    summary: dict[str, Any],
    pwaf: dict[str, Any],
    included: list[EvidenceKind],
) -> bytes:
    s = summary
    counts = pwaf.get("summary", {})
    lines = [
        f"# {template.title}",
        "",
        f"- Run: `{s['run_id']}`",
        f"- Repository: `{s['repo']}`",
        f"- Commit: `{s['head_sha']}` (base `{s['base_sha']}`)",
        f"- Pull request: {s['pr_url'] or 'not opened'}",
        f"- validate_pwaf: **{pwaf.get('overall')}** "
        f"({counts.get('PASS', 0)} pass, {counts.get('WARN', 0)} warn, "
        f"{counts.get('FAIL', 0)} fail, {counts.get('SKIP', 0)} skip)",
        f"- User-Agent: {'found' if s['user_agent']['found'] else 'not found'}",
        f"- Build report: {s['build_report']}",
        "",
        "## validate_pwaf checks",
        "",
        "| Status | Check | Detail |",
        "|---|---|---|",
    ]
    for check in pwaf.get("checks", []):
        lines.append(
            f"| {_md_cell(check.get('status'))} | {_md_cell(check.get('item'))} "
            f"| {_md_cell(check.get('detail'))} |"
        )
    lines += ["", "## Files in this pack", ""]
    lines += [f"- {names[kind]}" for kind in included]
    tree = s["tree"]
    lines += [
        "",
        "## How this was made",
        "",
        "PartyFact built this pack in the app, after the bundle check, from the published commit:",
        f"{tree['files']} file(s) were read without a checkout ({tree['skipped']} skipped: "
        "symlinks, submodules, oversized files and the directories validate_pwaf ignores"
        f"{'; the tree cap was reached' if tree['truncated'] else ''}). validate_pwaf is "
        f"`{PWAF_SOURCE}`. Repository content in this pack is untrusted.",
    ]
    return ("\n".join(lines) + "\n").encode()


def _with_check(pwaf: dict[str, Any], check: dict[str, str]) -> dict[str, Any]:
    """Append a PartyFact check to validate_pwaf's list and recount; any FAIL fails overall."""
    checks = [*pwaf.get("checks", []), check]
    summary = {k: sum(1 for c in checks if c.get("status") == k)
               for k in ("PASS", "FAIL", "WARN", "SKIP")}
    overall = "FAIL" if check["status"] == "FAIL" else pwaf.get("overall")
    return {**pwaf, "overall": overall, "checks": checks, "summary": summary}


def _fail_if_incomplete(pwaf: dict[str, Any], tree: HeadTree) -> dict[str, Any]:
    """Fail closed when validate_pwaf did not see every file it would have read.

    A commit over the file-count or size caps could otherwise push a hard-coded token out of the
    checked tree and get a PASS for the rest.
    """
    if not tree.incomplete:
        return pwaf
    check = {
        "status": "FAIL",
        "item": "evidence-tree-complete",
        "detail": f"{tree.incomplete} file(s) could not be checked (over the evidence size or "
        "count caps, or an unsafe or undecodable name), so validate_pwaf did not see the whole "
        "commit",
    }
    return _with_check(pwaf, check)


def build_evidence_pack(
    *,
    track: Track,
    tree: HeadTree,
    run_id: str,
    repo: str,
    base_sha: str,
    pr_url: str | None,
    partner_name: str | None = None,
    tps_ticket: str | None = None,
) -> EvidencePack:
    template = TEMPLATES[Track(track)]
    partner = partner_name or repo.split("/")[0]
    names = evidence_file_names(template, partner=partner, tps=tps_ticket)
    # Upstream skips every line with "//", so our own URL/warehouse scan is a separate check (#187)
    urls = scan_workspace_urls(tree.root)
    pwaf = _with_check(run_validate_pwaf(tree.root), url_scan_check(urls))
    pwaf = _fail_if_incomplete(pwaf, tree)
    proof = user_agent_proof(tree.root)
    report_path = _find_build_report(tree.root)
    report = report_path.read_bytes() if report_path is not None else None
    if report is not None and len(report) > MAX_BUILD_REPORT_BYTES:
        report = None
    summary: dict[str, Any] = {
        "version": EVENT_VERSION,
        "track": template.track.value,
        "title": template.title,
        "programme": template.programme,
        "run_id": run_id,
        "repo": repo,
        "base_sha": base_sha,
        "head_sha": tree.head_sha,
        "pr_url": pr_url,
        "pwaf": {"overall": pwaf.get("overall"), "summary": pwaf.get("summary", {})},
        "user_agent": {"found": proof["found"], "hits_total": proof["hits_total"]},
        "url_scan": {"found": urls["found"], "hits_total": urls["hits_total"]},
        "build_report": "found" if report is not None else "missing",
        "tree": {
            "files": tree.files,
            "skipped": tree.skipped_total,
            "truncated": tree.truncated,
        },
    }
    included = [EvidenceKind.OVERVIEW, EvidenceKind.PWAF]
    if report is not None:
        included.append(EvidenceKind.BUILD_REPORT)
    included.append(EvidenceKind.USER_AGENT)
    pwaf_doc = {
        "tool": "validate_pwaf",
        "source": PWAF_SOURCE,
        "run_id": run_id,
        "repo": repo,
        "head_sha": tree.head_sha,
        **pwaf,
    }
    content: dict[EvidenceKind, bytes] = {
        EvidenceKind.OVERVIEW: _overview_md(
            template=template, names=names, summary=summary, pwaf=pwaf, included=included
        ),
        EvidenceKind.PWAF: (json.dumps(pwaf_doc, indent=2, ensure_ascii=True) + "\n").encode(),
        EvidenceKind.USER_AGENT: _user_agent_md(template.title, proof),
    }
    if report is not None:
        content[EvidenceKind.BUILD_REPORT] = report
    files = tuple(EvidenceFile(names[kind], kind, content[kind]) for kind in included)
    return EvidencePack(template=template, files=files, summary=summary)
