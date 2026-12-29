"""The checklists: one versioned JSON file per partner type, in ``checklists/``.

A cycle keeps the version it started with (``validation_cycles.checklist`` is ``Checklist.ref``),
so a file that validations use is never edited: a change is a new ``<track>.v<N>.json``.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal, Self, get_args

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

TrackId = Literal["connected_isv", "mcpm", "built_on", "delta_sharing"]
Who = Literal["app", "partner_proof", "partner_confirms", "databricks"]
ProofSource = Literal["repo", "log", "demo", "diagram", "document"]
TRACKS: tuple[TrackId, ...] = get_args(TrackId)
CHECKLIST_DIR = Path(__file__).parent / "checklists"

# No ":", which separates the parts of an observation key
Id = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_]+(\.[a-z0-9_]+)*$")]
Text = Annotated[str, StringConstraints(pattern=r"\S")]
Page = Annotated[
    str, StringConstraints(pattern=r"^https://isvpartners\.databricks\.com/docs/[^\s]+$")
]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Fact(_Strict):
    id: Id
    question: Text


class Item(_Strict):
    id: Id
    title: Text
    why: Text
    must_pass: bool
    who: Who
    # Every group must be met; any one source in a group meets it.
    proof: tuple[Annotated[tuple[ProofSource, ...], Field(min_length=1)], ...]
    applies_when: tuple[Id, ...] = ()
    ask: Text
    question: Text
    source_url: Page
    note: Text | None = None

    @model_validator(mode="after")
    def _proof_fits_who(self) -> Self:
        if self.who in ("app", "partner_proof"):
            if not self.proof:
                raise ValueError(f"{self.id}: {self.who} needs at least one proof group")
        elif self.proof or self.must_pass:
            raise ValueError(f"{self.id}: {self.who} takes no proof and cannot be must-pass")
        if self.must_pass and any(set(group) == {"repo"} for group in self.proof):
            raise ValueError(f"{self.id}: a must-pass item can never require code")
        return self


class Checklist(_Strict):
    id: TrackId
    version: int = Field(ge=1)
    status: Literal["draft", "approved"]
    source_checked_on: date
    items: Annotated[tuple[Item, ...], Field(min_length=1)]
    facts: tuple[Fact, ...]

    @property
    def ref(self) -> str:
        """How a cycle names this checklist, such as ``connected_isv@1``."""
        return f"{self.id}@{self.version}"

    @model_validator(mode="after")
    def _ids_are_unique_and_known(self) -> Self:
        for kind, rows in (("item", self.items), ("fact", self.facts)):
            repeated = sorted(i for i, n in Counter(row.id for row in rows).items() if n > 1)
            if repeated:
                raise ValueError(f"{kind} ids repeat: {repeated}")
        unknown = {f for i in self.items for f in i.applies_when} - {f.id for f in self.facts}
        if unknown:
            raise ValueError(f"unknown facts: {sorted(unknown)}")
        return self


@lru_cache(maxsize=32)
def load_checklist(track: str, version: int) -> tuple[Checklist, str]:
    """The checklist and the SHA-256 of its file; ``LookupError`` when there is no such version."""
    path = CHECKLIST_DIR / f"{track}.v{version}.json"
    if track not in TRACKS or not path.is_file():
        raise LookupError(f"no checklist {track}@{version}")
    raw = path.read_bytes()
    checklist = Checklist.model_validate_json(raw)
    if (checklist.id, checklist.version) != (track, version):
        raise ValueError(f"{path.name} says it is {checklist.ref}")
    return checklist, hashlib.sha256(raw).hexdigest()


def load_ref(ref: str) -> tuple[Checklist, str]:
    """``load_checklist`` for a cycle's stored ``connected_isv@1``; ``LookupError`` also for a name
    that has no version number."""
    track, _, version = ref.partition("@")
    if re.fullmatch(r"[0-9]{1,9}", version) is None:
        raise LookupError("a checklist's name ends with @ and its version number")
    return load_checklist(track, int(version))


@lru_cache(maxsize=8)
def current_version(track: str) -> int:
    """The newest version of a track's checklist, which a new cycle starts with."""
    versions = [
        int(m.group(1))
        for p in CHECKLIST_DIR.glob(f"{track}.v*.json")
        if (m := re.fullmatch(rf"{re.escape(track)}\.v([0-9]+)\.json", p.name))
    ]
    if not versions:
        raise LookupError(f"no checklist for {track}")
    return max(versions)
