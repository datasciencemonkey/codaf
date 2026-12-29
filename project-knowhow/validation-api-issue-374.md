---
description: The validation API (#374). How to connect the parts that answer 503, how to tell open pages about a change, and why its errors skip the app-wide handler
---
# The validation API (#374)

Code: `backend/codaf/api/validations.py` (routes, views), `validation/next_step.py` (stage), `api/_validation_signals.py`.
Tests: `tests/test_validation_api_w6.py`.

- **Connecting a route that answers `not_available_yet`:** replace the `raise`, keep the path, the
  body and the reply. Its `Depends(_owned)` is the only owner check it has: remove that only when a
  record function that takes `owner` does the work.
- **After a committed change, call `signals.changed(validation_id)`.** `_write` does it for the
  routes; the runner must do it itself. It is safe from any thread and runs no query. Several
  changes in a row can arrive as one frame, so a frame means "read it again", never what changed.
- **The first frame comes when the page connects.** It covers a change made between the page's read
  and its connection, and everything missed while a dropped stream was reconnecting.
- **`stage_and_next_step` is the only place a stage is decided.** Pass `package_approved` only for an
  approval of the manifest as it would be built now.
- **`HTTPException(detail={...})` does not send an object in this app.** The app-wide handler turns
  it into a JSON string. These routes raise `RecordError(code)` and `_Route` answers from `ANSWERS`;
  a new code needs a line there, and a test fails without it.
- **A malformed body is never echoed.** The app-wide 422 repeats the input, and a lone surrogate in
  it cannot be encoded, so the reply itself would fail.
- **FastAPI's own keepalive (15 s) runs beside the generator,** so an endless stream can just wait
  for its event. To test an hour of it, shorten `fastapi.routing._PING_INTERVAL` and count.
  `httpx.ASGITransport` buffers the whole reply, so such a stream needs a hand-driven ASGI call.
