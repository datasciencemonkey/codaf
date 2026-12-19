"""Build an evidence pack in a killable child process (issue #181).

The tree rebuild, ``validate_pwaf`` and the User-Agent scan read repo content. Upstream's
regexes can be driven quadratic (its hard-coded-URL lookahead ``(?![>\\s]*["']?\\s*#)`` took
45 s on a 128 Ki-space line in one file), and a thread cannot be stopped. So the worker runs the
whole build in ``python -m codaf.evidence.runner``, in its own session, with a minimal
environment (no app secrets) and a wall-clock limit, and kills the process group on expiry.

Protocol: one JSON ``EvidenceSpec`` on stdin; the ``evidence_pack`` event payload as JSON on
stdout (exit 0), or a one-line error on stderr (exit 1).
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import codaf
from codaf.evidence.pack import build_evidence_pack
from codaf.evidence.tree import EvidenceTreeError, materialize_head_tree
from codaf.skills.partner import Track

EVIDENCE_TIMEOUT_SECONDS = 120.0
MAX_RESULT_BYTES = 16 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class EvidenceSpec:
    origin_bare_path: Path
    bundle_path: Path
    expected_bundle_sha256: str
    base_sha: str
    branch: str
    work_dir: Path
    track: Track
    run_id: str
    repo: str
    pr_url: str | None
    partner_name: str | None = None
    tps_ticket: str | None = None

    def to_json(self) -> str:
        fields = asdict(self)
        return json.dumps({k: str(v) if isinstance(v, Path) else v for k, v in fields.items()})

    @classmethod
    def from_json(cls, text: str) -> EvidenceSpec:
        raw = json.loads(text)
        for key in ("origin_bare_path", "bundle_path", "work_dir"):
            raw[key] = Path(raw[key])
        raw["track"] = Track(raw["track"])
        return cls(**raw)


def build_evidence(spec: EvidenceSpec) -> dict[str, Any]:
    """In-process build (the child's body): tree under ``work_dir/tree``, then the pack."""
    tree = materialize_head_tree(
        origin_bare_path=spec.origin_bare_path,
        bundle_path=spec.bundle_path,
        expected_bundle_sha256=spec.expected_bundle_sha256,
        base_sha=spec.base_sha,
        branch=spec.branch,
        dest=spec.work_dir / "tree",
    )
    pack = build_evidence_pack(
        track=spec.track,
        tree=tree,
        run_id=spec.run_id,
        repo=spec.repo,
        base_sha=spec.base_sha,
        pr_url=spec.pr_url,
        partner_name=spec.partner_name,
        tps_ticket=spec.tps_ticket,
    )
    return pack.event_data()


def child_env() -> dict[str, str]:
    """Only what the child needs: no token, key or app setting is inherited."""
    backend = str(Path(codaf.__file__).resolve().parents[1])
    return {"PATH": "/usr/bin:/bin:/usr/local/bin", "PYTHONPATH": backend, "LANG": "C.UTF-8"}


def build_evidence_in_subprocess(
    spec: EvidenceSpec, *, timeout: float = EVIDENCE_TIMEOUT_SECONDS
) -> dict[str, Any]:
    """Run ``build_evidence`` in a child; raise ``EvidenceTreeError`` on failure or timeout."""
    spec.work_dir.mkdir(mode=0o700)
    proc = subprocess.Popen(  # noqa: S603 - fixed argv; the spec travels on stdin
        [sys.executable, "-s", "-m", "codaf.evidence.runner"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=child_env(),
        cwd=spec.work_dir,
        start_new_session=True,
    )
    try:
        out, err = proc.communicate(spec.to_json().encode(), timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate()
        raise EvidenceTreeError(f"evidence build timed out after {timeout:.0f} s") from None
    if proc.returncode != 0:
        detail = err.decode(errors="replace").strip().splitlines()[-1:] or ["no output"]
        raise EvidenceTreeError(f"evidence build failed: {detail[0][:300]}")
    if len(out) > MAX_RESULT_BYTES:
        raise EvidenceTreeError("evidence build produced too much output")
    data = json.loads(out)
    if not isinstance(data, dict):
        raise EvidenceTreeError("evidence build returned no pack")
    return data


def main() -> int:
    try:
        data = build_evidence(EvidenceSpec.from_json(sys.stdin.read()))
    except Exception as exc:  # noqa: BLE001 - one token-free line for the parent's log
        print(f"{type(exc).__name__}: {exc}"[:300], file=sys.stderr)
        return 1
    sys.stdout.write(json.dumps(data, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
