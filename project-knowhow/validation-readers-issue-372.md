---
description: Validation evidence readers (#372) - how to tell a read video from a dropped one, the request shapes the gateway accepts, and what raises versus what is "unusable".
---
# Demo, diagram and document readers (#372)

Code: `backend/codaf/validation/{gateway,demo,diagram}.py`. Tests: `tests/test_validation_readers_w4.py` (fake HTTP transport). The facts below were seen live on 2026-12-27 through the real functions, as a user with a CLI token, with a made-up 30 s clip of static slides, a one-box diagram (png and pdf) and short texts.

- **Do not send `temperature`.** The evidence model answers 400 ("does not support the temperature parameter"). A fake transport cannot show this.
- **Parts that work** on `/ai-gateway/mlflow/v1/chat/completions`: `video_url` and `image_url` with a base64 data URL, and pdf as `{"type": "file", "file": {"filename", "file_data": "data:application/pdf;base64,..."}}`. A `system` message is accepted.
- **Input tokens prove the video was read**, because a dropped video can still get a confident answer. The clip cost about 73 tokens a second. Two consequences:
  - A fixed floor of 1000 is not enough. The partner's expectations (up to 8000 characters) can be about 2000 tokens on their own, so the floor is 1000 plus the prompt's bytes / 3.
  - A clip shorter than about 14 s stays under the floor and is reported as not read, even when it was.
- **A corrupt video or pdf is a 400**, so it raises `PermanentFailure`, not `unusable`.
- **What raises and what does not.** A failed call always raises (`AuthExpired`, `TemporaryFailure`, `PermanentFailure`), so the caller can park or end the work. `match` and `read_diagram` return `unusable` when the model answered but cannot be relied on. `read_points` and `propose_track` have no such value, so they raise `UnusableAnswer`; an empty list of points means "read, and nothing there".
- **Raise `from None` here.** httpx puts an illegal header value (the token) in its message, and Pydantic quotes the reply; a logged traceback would print either one.
- **Data markers are random per call**, so text in a document cannot close its own delimiter.
