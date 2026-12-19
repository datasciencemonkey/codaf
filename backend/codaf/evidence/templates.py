"""Evidence-pack templates, one per track (spec §10, §17; issue #181).

Every pack has the same four items: an overview (with the PR link), the ``validate_pwaf`` JSON,
the repo's ``build_report.md`` and the User-Agent proof. The templates differ in title and file
names.

**Connected ISV (PIRR)** follows Partner Engineering's PIRR file naming,
``NN — Partner — Doc type — TPS-XXXX``. In a PIRR folder, 00–03 and 05 are documents PE writes
(partner email, AUP, minutes, approval, closing). 04 is the Integration Overview, the technical
document this evidence supports. So the overview is ``04`` and the evidence files follow PE's own
letter-suffix scheme (as in 02a/02b, 05b): ``04a`` (PWAF validation), ``04b`` (build report),
``04c`` (User-Agent proof). The other tracks have no PE naming yet, so they use plain names with
the track as a prefix.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from codaf.skills.partner import Track


class EvidenceKind(StrEnum):
    OVERVIEW = "overview"
    PWAF = "validate_pwaf"
    BUILD_REPORT = "build_report"
    USER_AGENT = "user_agent"


MEDIA_TYPES: dict[EvidenceKind, str] = {
    EvidenceKind.OVERVIEW: "text/markdown; charset=utf-8",
    EvidenceKind.PWAF: "application/json",
    EvidenceKind.BUILD_REPORT: "text/markdown; charset=utf-8",
    EvidenceKind.USER_AGENT: "text/markdown; charset=utf-8",
}


@dataclass(frozen=True, slots=True)
class EvidenceTemplate:
    track: Track
    title: str
    programme: str | None
    # ``{partner}`` and ``{tps}`` (`` — TPS-1234`` or empty) are filled in per run.
    names: dict[EvidenceKind, str]


def _plain(prefix: str) -> dict[EvidenceKind, str]:
    return {
        EvidenceKind.OVERVIEW: f"{prefix}-evidence-overview.md",
        EvidenceKind.PWAF: f"{prefix}-validate_pwaf.json",
        EvidenceKind.BUILD_REPORT: f"{prefix}-build_report.md",
        EvidenceKind.USER_AGENT: f"{prefix}-user-agent-proof.md",
    }


TEMPLATES: dict[Track, EvidenceTemplate] = {
    Track.CONNECTED_ISV: EvidenceTemplate(
        track=Track.CONNECTED_ISV,
        title="Connected ISV evidence pack (PIRR)",
        programme="PIRR",
        names={
            EvidenceKind.OVERVIEW: "04 — {partner} — Integration Overview{tps}.md",
            EvidenceKind.PWAF: "04a — {partner} — PWAF Validation{tps}.json",
            EvidenceKind.BUILD_REPORT: "04b — {partner} — Build Report{tps}.md",
            EvidenceKind.USER_AGENT: "04c — {partner} — User-Agent Proof{tps}.md",
        },
    ),
    Track.MCPM: EvidenceTemplate(
        track=Track.MCPM, title="MCPM evidence pack", programme=None, names=_plain("mcpm")
    ),
    Track.BUILT_ON: EvidenceTemplate(
        track=Track.BUILT_ON,
        title="Built-On evidence pack",
        programme=None,
        names=_plain("built-on"),
    ),
    Track.DELTA_SHARING: EvidenceTemplate(
        track=Track.DELTA_SHARING,
        title="Delta Sharing evidence pack (PWAF)",
        programme="PWAF",
        names=_plain("delta-sharing"),
    ),
}

_PARTNER_DROP = re.compile(r"[^A-Za-z0-9 ._&()+-]")
TPS_RE = re.compile(r"TPS-[0-9]{1,8}")


def clean_partner(name: str | None) -> str:
    """A partner name safe inside a file name (no separators, no control characters)."""
    cleaned = " ".join(_PARTNER_DROP.sub("", name or "").split()).strip(" .")
    return cleaned[:60] or "Partner"


def evidence_file_names(
    template: EvidenceTemplate, *, partner: str | None, tps: str | None
) -> dict[EvidenceKind, str]:
    tps_part = f" — {tps}" if tps and TPS_RE.fullmatch(tps) else ""
    who = clean_partner(partner)
    return {kind: pattern.format(partner=who, tps=tps_part) for kind, pattern in
            template.names.items()}
