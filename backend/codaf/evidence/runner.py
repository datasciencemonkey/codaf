"""Build an evidence pack in a killable child process (issue #181).

The tree rebuild, ``validate_pwaf`` and the User-Agent scan read repo content. Upstream's
regexes can be driven quadratic (its hard-coded-URL lookahead ``(?![>\\s]*["']?\\s*#)`` took
45 s on a 128 Ki-space line in one file), and a thread cannot be stopped. So the worker runs the
whole build in an isolated child (``python -I``: no ``PYTHON*`` env, no user site, no cwd or
script dir on ``sys.path``, run from a fresh private cwd), in its own session, with a minimal
environment (no app secrets), a 2 GiB address-space limit and a wall-clock limit, and kills the
process group on expiry. The child still runs as the app's uid, so this bounds time and memory
and keeps repo content from steering imports; it is not a privilege boundary.

Protocol (``child_argv``): one JSON ``EvidenceSpec`` on stdin; the ``evidence_pack`` event
payload as JSON on stdout (exit 0), or a one-line error on stderr (exit 1).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import signal
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import codaf
from codaf.evidence.pack import build_evidence_pack
from codaf.evidence.tree import EvidenceTreeError, materialize_head_tree
from codaf.skills.partner import Track

EVIDENCE_TIMEOUT_SECONDS = 120.0
MAX_RESULT_BYTES = 16 * 1024 * 1024
CHILD_ADDRESS_SPACE_BYTES = 2 * 1024 * 1024 * 1024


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
    return {"PATH": "/usr/bin:/bin:/usr/local/bin", "LANG": "C.UTF-8"}


def child_argv() -> list[str]:
    """``python -I -c``: the app's own ``backend`` dir is the only path added to ``sys.path``."""
    backend = str(Path(codaf.__file__).resolve().parents[1])
    code = (
        f"import sys; sys.path.insert(0, {backend!r}); "
        "from codaf.evidence.runner import main; raise SystemExit(main())"
    )
    return [sys.executable, "-I", "-c", code]


def _kill_group(pid: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, signal.SIGKILL)


async def build_evidence_in_subprocess(
    spec: EvidenceSpec, *, timeout: float = EVIDENCE_TIMEOUT_SECONDS
) -> dict[str, Any]:
    """Run ``build_evidence`` in a child; raise ``EvidenceTreeError`` on failure or timeout.

    An asyncio subprocess, so no executor thread is held while repo content is checked. On the
    wall-clock limit, and when the awaiting task is cancelled (worker stop), the child's whole
    process group is killed before this returns or re-raises.
    """
    spec.work_dir.mkdir(mode=0o700)
    cwd = tempfile.mkdtemp(prefix="codaf_evidence_cwd_")
    proc: asyncio.subprocess.Process | None = None
    try:
        proc = await asyncio.create_subprocess_exec(
            *child_argv(),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=child_env(),
            cwd=cwd,
            start_new_session=True,
        )
        try:
            out, err = await asyncio.wait_for(
                proc.communicate(spec.to_json().encode()), timeout=timeout
            )
        except TimeoutError:
            raise EvidenceTreeError(f"evidence build timed out after {timeout:.0f} s") from None
    finally:
        if proc is not None and proc.returncode is None:
            _kill_group(proc.pid)
            with contextlib.suppress(Exception):
                await asyncio.shield(asyncio.wait_for(proc.wait(), timeout=5))
        shutil.rmtree(cwd, ignore_errors=True)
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
    import resource

    limit = CHILD_ADDRESS_SPACE_BYTES
    resource.setrlimit(resource.RLIMIT_AS, (limit, limit))  # inherited by its git children
    try:
        data = build_evidence(EvidenceSpec.from_json(sys.stdin.read()))
    except Exception as exc:  # noqa: BLE001 - one token-free line for the parent's log
        print(f"{type(exc).__name__}: {exc}"[:300], file=sys.stderr)
        return 1
    sys.stdout.write(json.dumps(data, ensure_ascii=True))
    return 0


