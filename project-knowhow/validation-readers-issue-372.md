---
description: Validation evidence readers (#372) - how to tell a read video from a dropped one, the request shapes the gateway accepts, and what raises versus what is "unusable".
---
# Demo, diagram and document readers (#372)

Code: `backend/codaf/validation/{gateway,demo,diagram}.py`. Tests: `tests/test_validation_readers_w4.py` (fake HTTP transport). The facts below were seen live on 2026-12-27 through the real functions, as a user with a CLI token, with a made-up 30 s clip of static slides, a one-box diagram (png and pdf) and short texts.

- **Do not send `temperature`.** The evidence model answers 400 ("does not support the temperature parameter"). A fake transport cannot show this.
- **Parts that work** on `/ai-gateway/mlflow/v1/chat/completions`: `video_url` and `image_url` with a base64 data URL, and pdf as `{"type": "file", "file": {"filename", "file_data": "data:application/pdf;base64,..."}}`. A `system` message is accepted.
- **Input tokens prove the video was read**, because a dropped video can still get a confident answer. Measured from 1 to 300 s: a video costs exactly 73 input tokens a second, at 360p and 720p alike, and sound only adds to that. The same prompt always counts the same.
  - **Do not estimate the text's tokens.** 8000 characters cost about 1700 tokens as English, but about 6900 as random hex, so no bytes-per-token guess is both safe and tight enough for a 5 s clip.
  - The check asks for 36 tokens a second beyond the text. When one token a byte (the most text can cost) does not settle it, the same request is sent once more without the video and with `max_tokens: 1`, and the two counts are subtracted. Its reply has `content: null`; only `usage` is read. Clips under about 30 s need this second call; long clips with short text do not.
- **A corrupt video or pdf is a 400**, so it raises `PermanentFailure`, not `unusable`.
- **What raises and what does not.** A failed call always raises (`AuthExpired`, `TemporaryFailure`, `PermanentFailure`), so the caller can park or end the work. `match` and `read_diagram` return `unusable` when the model answered but cannot be relied on. `read_points` and `propose_track` have no such value, so they raise `UnusableAnswer`; an empty list of points means "read, and nothing there".
- **Raise `from None` here.** httpx puts an illegal header value (the token) in its message, and Pydantic quotes the reply; a logged traceback would print either one.
- **Data markers are random per call**, so text in a document cannot close its own delimiter.
