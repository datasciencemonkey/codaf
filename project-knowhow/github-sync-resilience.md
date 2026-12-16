---
description: Resilient GitHub error mapping (#115). Typed `codaf.github.errors` taxonomy (rate limit / timeout / network), why a plain 403 is not a rate limit, bounded Retry-After + X-RateLimit-Reset parsing, the 504 / 502 / 429 route mapping for sync and device-flow start/poll, device flows that survive transient glitches, the raw-body token leak this closed, and the PTY test that SIGTERMs pytest on Arca.
---

# GitHub Sync & Device-Flow Resilience Know-How

Verified while building issue #115 (`backend/codaf/github/errors.py`, `client.py`, `vault.py`,
`backend/codaf/api/github.py`) with `tests/test_github_sync_resilience.py`: real
`httpx.MockTransport` upstreams and a real pgserver `db_conn`.

## Error taxonomy (`codaf.github.errors`)
- `GitHubAPIError(RuntimeError)` moved here from `client.py`. `client.py` still imports it, so
  `from codaf.github.client import GitHubAPIError` keeps working (publisher and older tests use it).
- `GitHubRateLimitError(GitHubAPIError)` carries `status_code` (403 or 429) and
  `retry_after_seconds: int | None`. Code that catches `GitHubAPIError` still catches it, so any
  route that maps rate limits must catch it **before** the generic `except GitHubAPIError`.
- `GitHubTransportError(RuntimeError)` is the base of `GitHubTimeoutError` (wraps
  `httpx.TimeoutException`) and `GitHubNetworkError` (wraps any other `httpx.TransportError`).
  Neither is a `GitHubAPIError` (no HTTP status came back) or a `GitHubAuthError`.
- `translate_transport_errors(action)` catches `TimeoutException` **first**, because it subclasses
  `TransportError`. The new message holds only the httpx class name, never `str(exc)`. The httpx
  exception stays on `__cause__` for debugging; httpx/OS messages never include request headers.

## Rate-limit classification (GitHub docs semantics)
- Rate limited means HTTP 429, or HTTP 403 with `X-RateLimit-Remaining: 0` or a `Retry-After`
  header (secondary limits). A **plain 403** like "Resource not accessible by integration" (even
  with `X-RateLimit-Remaining: 4999`) is a permissions error and stays **502**. A 404 or 5xx is
  never a rate limit, whatever its headers say.
- `parse_retry_after_seconds` prefers `Retry-After` (delta-seconds or HTTP-date), then falls back
  to `X-RateLimit-Reset` (UTC epoch minus now). It returns `None` for missing, garbage, `1.8e9`,
  zero, negative, or past values, and clamps to 24h. The digit count is capped before `int()` so
  a hostile header cannot force bignum parsing.
- Guard digits with `isascii() and isdigit()`. `"４５".isdigit()` is True and `int("４５") == 45`.
  `httpx.Headers` rejects non-ASCII *str* values when you build them, but wire bytes decode as
  UTF-8, so full-width digits can still arrive. Test with `httpx.Headers([(b"Retry-After", ...)])`.
- `httpx.Headers.get` is case-insensitive, so the helpers take `httpx.Headers`, not a plain dict.

## Route mapping (`api/github.py`)
| Upstream failure | HTTP | `detail` |
|---|---|---|
| `GitHubTimeoutError` | 504 | `GitHub timed out while {syncing issues / starting sign-in / checking sign-in}. Try again in a moment.` |
| `GitHubNetworkError` | 502 | `Could not reach GitHub (network error). Check connectivity and try again.` |
| `GitHubRateLimitError` | 429 + `Retry-After` when known | `GitHub API rate limit reached — resets in ~N min.` / `— try again in ~N s.` (<60s) / `— try again shortly.` |
| other `GitHubAPIError` (sync) | 502 | `GitHub API error ({status}): {GitHub JSON message}` (unchanged) |

- Unchanged: 401 when signed out, 404 for an unknown factory, 503 when unconfigured, and 400 for
  definitive device-flow errors such as `GitHub device flow start failed (500)` or an unknown flow_id.
- The uniform ErrorEnvelope (`observability.py`) maps 429 to `RATE_LIMITED` but has **no 504
  entry**, so 504 responses carry `error.code == "INTERNAL_ERROR"`. Adding
  `504: "UPSTREAM_TIMEOUT"` there is a one-line follow-up, out of scope for a GitHub-only change.

## Security: raw upstream bodies were echoed (fixed)
- Before #115, `_request` fell back to `resp.text` when the body was not JSON. A non-JSON 5xx
  body was copied verbatim into the 502 `detail` and could carry `Authorization: Bearer ...`. The
  red test proved the token reached the browser.
- `safe_upstream_message` now uses only GitHub's JSON `message`, falling back to the HTTP reason
  phrase. It redacts the in-memory token (`[redacted]`) and caps the result at 300 chars.
  Rate-limit errors use a fixed message and never echo the upstream body.

## Device flow survives transient glitches
- In `poll_device_flow`, timeouts, network errors, and rate limits on the token exchange or the
  `/user` lookup do **not** pop the pending flow, so the frontend's next poll can still finish
  sign-in. Only definitive answers (OAuth `error`, empty token, `workflow` scope, `/user` 4xx/5xx)
  discard it. Only the two network calls are wrapped, so `GitHubAuthError` passes through untouched.

## Testing pitfalls
- Raise httpx errors from a `MockTransport` handler with `request=request`
  (`raise httpx.ReadTimeout("...", request=request)`). Put the token in the httpx message to prove
  it is never reflected.
- `ASGITransport` re-raises unhandled app exceptions by default. Before the fix, a timeout showed
  up in the red run as the raw `httpx.ReadTimeout` escaping the route, not as a 500.
- Compare `resp.json()["detail"]`, not the whole body: HTTPExceptions also carry an `error`
  envelope with a random `request_id`.
- On Arca, `tests/test_terminal.py::test_pty_session_manager_and_rest_api_lifecycle` SIGTERMs the
  whole pytest run (exit 143, even under `setsid`): `os.killpg(os.getpgid(pid), ...)` in
  `terminal/manager.py` hits pytest's own group. For a local full run, use
  `--deselect tests/test_terminal.py::test_pty_session_manager_and_rest_api_lifecycle` and let CI
  run it.
- If a worktree's `.venv` is a symlink to another worktree's venv, its editable `.pth` points at
  that other checkout. pytest still tests local code because `pythonpath = ["backend", "."]` puts
  the local `backend` first: tracebacks show relative `backend/codaf/...` paths. Plain
  `.venv/bin/python -c "import codaf"` does not.
