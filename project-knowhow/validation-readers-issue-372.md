---
description: Validation evidence readers (#372) - how to tell a file that was read from a dropped one, why the reply is hostile input, the request shapes the gateway accepts, and what raises versus what is "unusable".
---
# Demo, diagram and document readers (#372)

Code: `backend/codaf/validation/{gateway,demo,diagram}.py`. Tests: `tests/test_validation_readers_w4.py` (fake HTTP transport). The facts below were seen live on 2026-12-27 through the real functions, as a user with a CLI token, with a made-up 30 s clip of static slides, a one-box diagram (png and pdf) and short texts.

- **Do not send `temperature`.** The evidence model answers 400 ("does not support the temperature parameter"). A fake transport cannot show this.
- **Parts that work** on `/ai-gateway/mlflow/v1/chat/completions`: `video_url` and `image_url` with a base64 data URL, and pdf as `{"type": "file", "file": {"filename", "file_data": "data:application/pdf;base64,..."}}`. A `system` message is accepted.
- **Input tokens prove a file was read**, because a dropped one can still get a confident answer. `gateway.file_tokens` returns what the files cost beyond the text.
  - **Do not estimate the text's tokens.** 8000 characters cost about 1700 tokens as English, 6900 as random hex and 260 as spaces. When one token a byte (the most text can cost) does not settle it, the same request is sent once more with only its text and `max_tokens: 1`, and the two counts are subtracted. The same prompt always counts the same. That reply has `content: null`; only `usage` is read.
  - **Video:** one frame a second, 73 tokens each, at 360p and 720p alike (1 to 300 s). The frame count is the length rounded (5.1 s is 5, 5.5 s is 6), so a clip read in full can look half a second short. Sound adds about 32 a second, and the reply does not say how much was sound.
  - **Only the picture (73 a second) can refuse a video; missing sound never does.** A sound track can be silent or shorter than the picture. With `has_sound=True` the evidence of `match`, and the second value `read_points` returns, carry `sound_read`: `true` from 100 tokens a second (not 105, because the 32 is approximate), `false` when the cost is the picture's alone, within half a frame, and `null` in between or when the count failed. Without the flag nothing is recorded.
  - **How the gateway bills a silent or partial sound track has not been measured.** If it bills silence like sound, a silent track reads as `true`.
  - **Sound can still make up for missing frames, with or without the flag.** Sound alone looks like 44% of the picture, under the half that is required, so a dropped picture is refused. But about 70% of a clip with sound, or 56% of the picture with all of the sound, costs the same as the whole picture without sound: it passes as fully read, with `sound_read: false`. For the same reason `match` can accept a moment whose frames were not read.
  - **Images:** 1066 to 1102 tokens for any png or jpeg from 16 to 4000 pixels wide. **Pdf:** about 580 a page, even a blank one.
  - "Not there" and the list of points need the whole video. A moment counts only inside the part that was read.
- **The reply is hostile input**, because an upload can shape it. A regex that stripped the code fence (`\s*\n(.*)\n\s*` over newlines) took 17 s on 3 KB and stopped the event loop. Use `startswith`/`partition`, cap the reply while it streams, and time every step on worst-case text.
- **A corrupt video or pdf is a 400**, so it raises `PermanentFailure`, not `unusable`.
- **What raises and what does not.** A failed call always raises (`AuthExpired`, `AccessDenied`, `TemporaryFailure`, `PermanentFailure`), so the caller can park or end the work. `match` and `read_diagram` return `unusable` when the model answered but cannot be relied on. `read_points` and `propose_track` have no such value, so they raise `UnusableAnswer`; an empty list of points means "read, and nothing there".
- **401 and 403 are different.** 401 is `AuthExpired`: a new sign-in fixes it. 403 is `AccessDenied` with code `needs_grant`: the sign-in is fine but lacks permission, so waiting for a new one would never end.
- **A per-read timeout does not bound a call.** httpx starts it again at every chunk, so a reply that trickles in never times out. `CALL_SECONDS` (300 s) limits each request. One item can send three (the question, asking again, and the count), so it can take up to 900 s.
- **A test of a size cap needs a finite stream.** An endless fake reply fills the machine's memory the moment the cap is broken.
- **Raise `from None` here.** httpx puts an illegal header value (the token) in its message, and Pydantic quotes the reply; a logged traceback would print either one.
- **Data markers are random per call**, so text in a document cannot close its own delimiter.
