# Test Split: `chrome` Marker, Chrome CI Job, pytest-xdist

Test-suite PR 1 (2026-12-19). The rule itself is AGENTS.md §5 rule 10 (testing discipline).

## Two suites
- **Fast** (default): `uv run --no-sync pytest -q`. `pyproject.toml` `addopts = ["-m", "not chrome and not terminal", "-n", "4"]` (the `terminal` group came in #160, see `remove-night-owl-160.md`). Measured on the Arca at #158: 1,168 passed, 42 s wall, versus 77 s serial.
- **Chrome**: `CODAF_REQUIRE_CHROME=1 uv run --no-sync pytest -q -m chrome`. A `-m` on the command line replaces the one in `addopts` (argparse keeps the last one). Measured: 8 passed, 97 s wall with `-n 4`, versus about 254 s serial before the matrix gate.
- To debug serially, add `-n 0`. `-p no:xdist` also works, but it then rejects the `-n` in `addopts`, so use `-n 0`.

## Why the CUJs were silently skipped in CI
- Playwright was not in `uv.lock`, and the backend job never built `frontend/dist`. Every e2e file had its own `skipif(not _has_playwright_and_chrome())`, so CI reported green with every CUJ skipped.
- The fix:
  - `playwright==1.65.3` and `pytest-xdist` are dev dependencies in the lock.
  - A separate `chrome` CI job runs `npm ci && npm run build`, `uv sync --frozen`, and checks the runner's preinstalled `/usr/bin/google-chrome`. ubuntu-latest ships Google Chrome, so no `setup-chrome` or `playwright install` is needed: Playwright drives the system binary through `executable_path`.
  - That job runs `pytest -m chrome` with `CODAF_REQUIRE_CHROME=1`.

## `tests/conftest.py` owns the chrome gate
- Every `tests/test_e2e_*.py` has `pytestmark = pytest.mark.chrome`. The per-file `skipif` decorators and `_has_playwright_and_chrome` are gone.
- The `pytest_runtest_setup` hook (`tryfirst`) checks three things for chrome-marked items: `google-chrome`, `importlib.util.find_spec("playwright")`, and `frontend/dist/index.html`. When one is missing it skips with the exact reason, or fails under `CODAF_REQUIRE_CHROME=1`.
- Under `CODAF_REQUIRE_CHROME=1`, the `pytest_runtest_makereport` hookwrapper turns any skip of a chrome test into a failure. That includes a `pytest.skip()` in a test body and a stale `skipif` brought in from an older branch.
- `pytest_collectreport` does the same for a module-level skip of a `test_e2e_*.py` file, such as `importorskip` or `skip(allow_module_level=True)`.
- `xfail` is left as xfail. None of the CUJs uses it, so keep it that way.
- `pytest_itemcollected` auto-marks any `test_e2e_*.py` item that lacks the marker. A new CUJ file that forgets `pytestmark` still lands in the chrome job, not the fast one. Write the `pytestmark` line anyway, so the file says what it is.

## xdist and the `AF_UNIX path too long` trap
- `sun_path` holds 108 bytes. The default tmp root is `/tmp/pytest-of-<user>/pytest-<N>/`, and xdist adds `popen-gw<N>/`, so sockets under `tmp_path` overflowed with a long user name. For example: `.../popen-gw2/test_path_a_returns_503_auth_r0/sock_obo/path-a.sock`.
- The fix is in `conftest.py`: a `tryfirst` `pytest_configure` on the controller sets `config.option.basetemp = tempfile.mkdtemp(prefix="cpt-")` and removes it at cleanup. xdist derives each worker's basetemp from the controller's (`<basetemp>/popen-gwN`), so one setting covers all workers.
  - An explicit `--basetemp` wins.
  - A unique `mkdtemp` (not a fixed path) keeps concurrent runs in other worktrees from deleting each other's dirs, because pytest `rm -rf`s a given basetemp.
  - The root is created under `/tmp`, not `$TMPDIR`. macOS's `/var/folders/.../T/` is long enough to overflow again.
  - Trade-off: tmp dirs of failed tests are deleted at exit. Pass `--basetemp=/tmp/x` to keep them.
- `pg_dsn` is session-scoped, so each xdist worker starts its own pgserver under `/tmp/codaf_pg_*`. That is safe in parallel.

## Screenshot matrix gate (`tests/cuj_matrix.py`)
- `views(VIEWS)` and `THEMES` give the full 2 viewports x 2 themes only when `CODAF_CUJ_SCREENSHOT_DIR` is set. Otherwise each CUJ loop walks its first viewport (desktop) in light only.
- Every one-off action inside a loop is guarded by `view == "desktop" and theme == "light"`, and desktop is the first viewport in every `VIEWS`. Later steps therefore never depend on a phone or dark pass.
- Assertions inside those loops are unchanged. Phone-only and dark-only checks, such as the Home shell's `phone=True` layout probes and `GROUND["dark"]`, now run only in the matrix. Run the matrix for visual and responsive work.
- The Floor's first-session CUJ (`tests/test_e2e_floor_cuj.py`, #249) runs its flow once (desktop light) and shoots each step through the matrix in fresh tabs, so the matrix adds screenshots, never a second run of the flow.
- **The matrix makes a CUJ minutes long, so a seeded relative time ages (#360).** The preview shell seeds `run-work` once at boot, and the Floor reads a running run "quiet" after 60 s with no event (`QUIET_MS`). `_check_runs_surface_209`'s "Working · 2 events" passed only while the steps before it took under a minute: about 41 s in the normal run, 36–42 s in the matrix on main, and 104 s in the #349 worker's matrix run, which read "Working · quiet 1m". Their shot times show the 70 s terminal matrix ran before it, from a working-tree order that was never committed (every committed #349 order runs it last). #360 reproduced the failure with that order: the matrix failed and the normal run passed at 41 s. CPU pinning barely moves it, because fixed waits dominate (networkidle, the GitHub poll, 20 legacy-redirect pages). A step that asserts a time-relative word, or shoots a live run for the matrix (the terminal step), re-stamps its row right before each pass, the way the backend does (`_touch_running` mirrors `Worker._touch_running`), and never relies on its place in the order.
- **A hidden feature's CUJs are `xfail(run=False)`, never skipped (#249):** under `CODAF_REQUIRE_CHROME=1` any skip of a chrome test fails, but an xfail report carries `wasxfail`, which the conftest lets through. The three terminal CUJs use it with one reason (`TERMINAL_HIDDEN`).
- **Long test ids hang CI `-v` (#187):** a `bytes` parametrize value becomes the node id; a 32 MiB one hung the backend job for an hour on the log pipe. Use explicit `ids=` for large or binary inputs (`project-knowhow/skills-mcp-187.md`).
