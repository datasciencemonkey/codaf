---
description: Models for answers from files, spike S1 (2027-01-02) - which endpoint lists the models, how Claude takes a picture and a pdf on the app's path and what they cost, what it says to a video, how long Gemini takes on a 3- and a 14-minute clip, whether 24 MB fits, and whether 26 questions come back in one well-shaped reply.
---
# Models for answers from files (spike S1, #615)

Seen live on the dev workspace on 2027-01-02, as the owner, with a short-lived CLI token kept in memory. Every model call went to `/ai-gateway/mlflow/v1/chat/completions` with the body `gateway._body` builds: the system rules, then the text and file parts, and no `temperature`. Only made-up files were used:

- a 1280x800 png of a made-up loader's architecture (9 boxes, drawn with headless Chrome);
- the same page as a one-page pdf;
- a 320x200 png;
- silent 720p clips made with ffmpeg (static text screens, 5 fps).

The spike made 30 model calls and 6 listing calls. "File tokens" are counted the way `gateway.file_tokens` counts them: the call's input tokens minus those of the same text sent alone with `max_tokens: 1`.

## 1. Listing the models

- **`GET /ai-gateway/mlflow/v1/models` answers 200 on the owner's token**, in about 6 s. The reply has OpenAI's list shape: `data[]` of `{id, object, created, owned_by, shutdown_date}`. `id` is the name to send, for example `system.ai.gemini-4-argon`.
- **It lists every model service the caller can query, not only `system.ai`.** Here that was 355 services. 70 were `system.ai` (the UC list has 71; the one-service gap was not explained), and the rest came from other catalogs of the workspace. `owned_by` is `databricks` or `organization`.
- **It does not say what a model can take**: no input types, no context size, no API types. The only ways to learn which models read a video are to ask one (section 2) or to keep a list in code.
- `shutdown_date` is set for 7 `system.ai` models. One of those dates had already passed, and that model was still listed.
- `/ai-gateway/anthropic/v1/models` lists 20 models: the 17 `system.ai` Claude models and 3 others. Its `max_input_tokens` is 0. `/ai-gateway/codex/v1/models` lists 35 models, by `slug`.
- The UC list, `GET /api/2.1/unity-catalog/model-services?parent=schemas/system.ai` (what `databricks ai-gateway list-model-services` calls), gives each service's `supported_api_types`. 66 of the 71 list `mlflow/v1/chat/completions`, and every Gemini 4 model also lists `gemini/v1/generateContent`. It still gives no input types. An app cannot ask for the `unity-catalog` scope (AGENTS §6), so the app cannot use this list.
- **Not tried:** the same listing on the app's OBO token (scopes such as `ai-gateway`). Also not tried: whether a service the caller may not query is left out. That needs a second user.

## 2. Claude with a picture, a pdf and a video

- **A picture works as the app sends it.** `image_url` with a base64 data URL answers on `system.ai.claude-opus-5-5` and `system.ai.claude-sonnet-5-5`, and both read all 9 box titles.
- **The app's pdf part is refused.** `{"type": "file", "file": {"filename", "file_data"}}` gets a 400 `INVALID_PARAMETER_VALUE`: "Content type in user messages can only be 'text', 'image_url', or 'document'." Anthropic's shape works: `{"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": "<base64>"}}`. Gemini refuses that shape with a 400 ("only 'text', 'file', 'image_url', 'video_url', or 'audio_url'"). **So the pdf part depends on the model family.**
- **A video is refused at once.** `video_url` gets the same 400 on both Claude models, in 0.1 to 0.2 s. `gateway._post` turns that into `PermanentFailure("http_400")`.
- **File tokens for the same files.** The text alone counted 157 tokens on Gemini and 170 on Claude.

| File | gemini-4-argon | claude-opus-5-5 | claude-sonnet-5-5 |
|---|---|---|---|
| png, 1280x800 | 1094 | 1337 | 1337 |
| pdf, one page (the same picture) | 716 | 1885 | 1885 |
| png, 320x200 | not sent | not sent | 99 |

- **On Claude, a picture costs more the bigger it is:** 99 tokens at 320x200 and 1337 at 1280x800. Gemini's cost does not change with size (#372: 1066 to 1102 for any png or jpeg).
- **`diagram.MIN_FILE_TOKENS` (290) only fits Gemini.** On Claude, a real 320x200 picture costs 99 tokens, so the check would call it unread. A Claude reader needs its own limit, worked out from the picture's size. Its pdf page also costs a different amount (1885 against Gemini's 716 for this page).
- `max_tokens: 1` for the text-only count works on both Claude models (200, `content: null`). That includes Opus, which thinks by default.
- **Reply form.** Opus's `content` is a list: `reasoning`, then `text`. Sonnet's is a string. Gemini's is a list with one `text` part. `gateway._text` reads all three.
- **Time.** Gemini took 3 to 7 s for a picture or a pdf, Sonnet 0.9 to 1.6 s, and Opus 2 to 3 s.

## 3. Gemini on long clips, and the 24 MB cap

The question asked when the words "SQL warehouse" first appear and how many screens the clip shows, as JSON. Each reply was about 20 output tokens.

| Clip | File | Request | Seconds | Input tokens | File tokens |
|---|---|---|---|---|---|
| 3 min, 720p | 85 KB | 114 KB | 7.6 and 4.5 | 13,355 | 13,140 (73.0 a second) |
| 14 min, 720p | 314 KB | 420 KB | 6.8 and 5.5 | 61,535 | 61,320 (73.0 a second) |
| 3 min, 720p, noise | 23,959,626 B | 31,947,160 B | 18.5 | 13,355 | 13,140 |

- **Every time was right**: 1:30 in the 3-minute clips and 9:00 in the 14-minute one.
- **The clip's length hardly changed the time. Its size did**: the 32 MB request took 18.5 s, against 4.5 to 7.6 s for the small 3-minute clip. That was measured from the spike machine, not from an app. Clips with motion or sound were not timed.
- **73 tokens a second held for the full 14 minutes.** So the estimate in #615 of about 88k tokens for 14 minutes with sound is 61,320 for the picture plus about 32 a second for the sound (#372). The sound part was not measured here.
- **A 24 MB demo fits.** The largest demo, `file_checks.MAX_BYTES["demo"]` (24,000,000 bytes), is 32,000,000 bytes in base64. That leaves 1,554,432 bytes of `MAX_REQUEST_BYTES` (32 MiB) for the JSON, the rules and the prompt. The whole request for the 23.96 MB clip was 31,947,160 bytes, and the gateway answered 200.

## 4. 26 questions in one reply

- The prompt (2.6 KB) held the 26 Connected facts of `connected_isv.v1.json`. It went with the 1280x800 png and asked for the reply shape planned in #615: `{"what_it_is", "answers": {"<fact id>": {"seen": "yes" | "against" | "not_found", "labels": [...], "page": n | null}}}`.
- **All 9 replies had the right shape**, 3 each from gemini-4-argon, claude-sonnet-5-5 and claude-opus-5-5. Each was valid JSON and had exactly the 26 ids. `seen` was always one of the three values and `labels` a list of strings. `page` was always there, as null or a number, and there were no extra keys. No `max_tokens` was sent.
- **Cost of one reply:**
  - Gemini: 1833 tokens in, about 800 out, 12.7 to 22.3 s.
  - Sonnet: 2319 in, about 1055 out, 5.4 to 5.7 s.
  - Opus: 2319 in, 1578 to 1695 out (with its reasoning), 12.0 to 12.8 s.
- **The answers were not graded.** This only shows that one call can carry all 26 questions. Whether the answers are right is for the gate to measure.

## What this means for the plan

- The Settings list can come from `GET /ai-gateway/mlflow/v1/models` (names and `shutdown_date`), if the app's token may call it. The list does not say what a model can read, so keep a table in code, or probe. A `video_url` part sent to a Claude model came back 400 in 0.1 to 0.2 s; a short probe clip to tell video models apart was not tried.
- A reader that may run on Claude needs two things per model family:
  - the pdf part: `file` for Gemini, `document` with `source` for Claude;
  - the file-token limit: a fixed one for Gemini, one worked out from the picture's size for Claude. A pdf page needs its own number on each.
- The demo reader stays on Gemini, because Claude refuses `video_url` with a 400.
- One call on a 14-minute clip takes a few seconds, so one call per file is fine for time. The 24 MB cap holds.
- One call carrying all 26 questions came back in the right shape every time, on all three models.

## Not tried

- The app's OBO token, for the listing or for calls.
- Other Gemini models.
- A pdf of several pages.
- A very large picture on Claude.
- Clips with motion or a sound track.
- The `audio_url` part that Gemini names.
- Rate limits.
- Whether the answers are right.
- A short probe clip, to tell a video model from one that takes no video.
