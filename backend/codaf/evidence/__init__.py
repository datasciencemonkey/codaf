"""Per-run evidence packs (spec §10, §14 step 6; issue #181).

After the bundle check passes and the PR is open, the worker rebuilds the head tree from the
downloaded bundle (``tree``), runs the vendored ``validate_pwaf`` on it in the app
(``validate``), finds the User-Agent proof (``user_agent``) and the repo's ``build_report.md``,
and names the files with the run's track template (``templates``, ``pack``).
"""

from codaf.evidence.pack import EvidenceFile, EvidencePack, build_evidence_pack
from codaf.evidence.store import (
    EvidenceUnavailableError,
    load_evidence_files,
    load_evidence_summary,
)
from codaf.evidence.templates import TEMPLATES, EvidenceKind, EvidenceTemplate
from codaf.evidence.user_agent import user_agent_proof
from codaf.evidence.validate import run_validate_pwaf
from codaf.source_tree.tree import EvidenceTreeError, HeadTree, TreeLimits, materialize_head_tree

__all__ = [
    "TEMPLATES",
    "EvidenceFile",
    "EvidenceKind",
    "EvidencePack",
    "EvidenceTemplate",
    "EvidenceTreeError",
    "EvidenceUnavailableError",
    "HeadTree",
    "TreeLimits",
    "build_evidence_pack",
    "load_evidence_files",
    "load_evidence_summary",
    "materialize_head_tree",
    "run_validate_pwaf",
    "user_agent_proof",
]
