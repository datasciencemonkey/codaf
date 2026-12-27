---
description: The one route that takes more than 1 MiB, and what its handler must do for itself.
---
# The upload route's body limit (#375)

- `scope["path"]` is already decoded, so `val_1%2Ffiles` looks exactly like the upload path (and
  Starlette routes it there). `TrustBoundaryMiddleware` also compares `raw_path`, the path as sent.
- The body of this route is not hashed. `request_body_sha256()` therefore returns the hash of an
  **empty** body, so do not use an `Idempotency-Key` here with that hash: two different files would
  look like the same request. Use the hash the route computes while it streams.
- Past the ceiling, `receive` raises `HTTPException(413)` on every read. It does not send
  `http.disconnect`, because a careless reader can take that for the end of the file. A route that
  catches `Exception` around its read loop must let this one through.
- A client that leaves mid-body raises Starlette's `ClientDisconnect` from `request.stream()`:
  treat the upload as failed.
