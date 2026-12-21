"""Forwarding shim, kept only for the CI chrome job's Agent Bricks step (#182). Delete it with that
step of ``.github/workflows/ci.yml`` (a cross-lane follow-up to #249; an ``fe-`` branch may not
edit the workflow).

S9 (#249) retired this file's workstation CUJ. Its chat leg through the embedded Agent Bricks
main agent lives on in the Floor's first-session CUJ, which always runs that agent (the real
``dispatch_run``) in the default ``-m chrome`` run. The CI step runs this file with
``CODAF_MAIN_AGENT=agentbricks``; only then does it collect that CUJ, so the default run never
collects it twice.
"""

from __future__ import annotations

import os

import pytest

pytestmark = pytest.mark.chrome

if (os.environ.get("CODAF_MAIN_AGENT") or "").strip().lower() == "agentbricks":
    from test_e2e_floor_cuj import test_floor_first_session_in_real_chrome  # noqa: F401
