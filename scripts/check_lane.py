"""Keep a factory PR branch inside its lane (AGENTS.md "Two factories, one contract", #198).

Branches named ``factory/code-a-f/{fe,be,contract}-issue-<N>-<slug>`` belong to a lane:

* ``fe``: only ``frontend/**`` and the UI CUJs ``tests/test_e2e_*``;
* ``be``: anything except ``frontend/**`` and ``shared/**``;
* ``contract``: ``shared/**``, ``backend/codaf/api/**`` (the view models in ``views.py`` and the
  routes' ``response_model`` lines), the export and lane scripts, ``tests/**`` and the CI
  workflow that runs them.

Every lane may also touch the shared docs (``docs/**``, ``project-knowhow/**``, ``AGENTS.md``,
``.gitignore``), which every PR updates. Any other branch (``main``, a human branch, a release)
has no lane and is not checked, so this is a no-op outside factory PRs. In CI the branch is
``GITHUB_HEAD_REF`` (set on ``pull_request`` events only) and the base is
``origin/$GITHUB_BASE_REF``.

Standard library only: CI runs it with the runner's ``python3``.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections.abc import Iterable, Sequence
from fnmatch import fnmatchcase

BRANCH = re.compile(r"^factory/code-a-f/(fe|be|contract)-issue-[0-9]+-[A-Za-z0-9._-]+$")
COMMON = ("docs/**", "project-knowhow/**", "AGENTS.md", ".gitignore")
ALLOWED: dict[str, tuple[str, ...]] = {
    "fe": (*COMMON, "frontend/**", "tests/test_e2e_*"),
    "contract": (
        *COMMON,
        "shared/**",
        "backend/codaf/api/**",
        "scripts/export_openapi.py",
        "scripts/check_lane.py",
        "tests/**",
        ".github/workflows/ci.yml",
    ),
}
FORBIDDEN: dict[str, tuple[str, ...]] = {"be": ("frontend/**", "shared/**")}


def lane_of(branch: str) -> str | None:
    match = BRANCH.match(branch)
    return match.group(1) if match else None


def _matches(path: str, pattern: str) -> bool:
    if pattern.endswith("/**"):
        return path.startswith(pattern[:-2])
    return fnmatchcase(path, pattern)


def violations(lane: str, paths: Iterable[str]) -> list[str]:
    """The changed paths this lane may not touch."""
    if lane in FORBIDDEN:
        return [p for p in paths if any(_matches(p, g) for g in FORBIDDEN[lane])]
    return [p for p in paths if not any(_matches(p, g) for g in ALLOWED[lane])]


def changed_paths(base: str) -> list[str]:
    # --no-renames: a move out of a lane shows its old path too
    out = subprocess.run(  # noqa: S603
        ["git", "diff", "--name-only", "--no-renames", f"{base}...HEAD"],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return [line for line in out.splitlines() if line]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--branch", default=os.environ.get("GITHUB_HEAD_REF", ""))
    parser.add_argument(
        "--base", default=f"origin/{os.environ.get('GITHUB_BASE_REF') or 'main'}"
    )
    args = parser.parse_args(argv)
    lane = lane_of(args.branch)
    if lane is None:
        print(f"check_lane: {args.branch or 'no PR branch'} has no lane; nothing to check")
        return 0
    bad = violations(lane, changed_paths(args.base))
    if not bad:
        print(f"check_lane: {args.branch} stays in the {lane} lane")
        return 0
    print(f"check_lane: {args.branch} is a {lane}- branch, but it touches:", file=sys.stderr)
    for path in bad:
        print(f"  {path}", file=sys.stderr)
    print(
        "Split the change: other lanes' paths go in their own PR (AGENTS.md, "
        '"Two factories, one contract").',
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
