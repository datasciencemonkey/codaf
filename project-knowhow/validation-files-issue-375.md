---
description: Validation uploads (#375) - how the Files API behaves for streamed uploads, partial files and ranges, what callers of volumes.py and file_checks.py must do, and which good-looking files the checks refuse
---
# Private volume and file checks (#375)

Code: `backend/codaf/validation/{volumes,file_checks}.py`. Tests: `tests/test_validation_volumes_w7.py`, `tests/test_validation_file_checks_w7.py`. The Files API facts were seen live on 2026-12-27 through `volumes.py`, as a user with a CLI token, on a new managed volume.

## Files API (`/api/2.0/fs/files/Volumes/...`)
- **A chunked `PUT` with no `Content-Length` works** (20 MB, 204), and parent folders are created. `overwrite=false` on a path in use is 409 and keeps the file.
- **A `PUT` cut off mid-body leaves no file** (404 right after). `upload` still sends a `DELETE`, because that is not a documented promise.
- **`GET` takes one `Range`:** 206 with `Content-Range`; an end past the file is shortened; a start past it is 416.
- An unknown volume is 404, the same as a missing file.

## What a caller must do
- **Run `record.check_volume_roles` before every upload.** `upload` refuses paths outside the volume it is given, but only the record knows which volume is the private one.
- **Give every upload a new file id.** After any failure except 409, the path is deleted.
- **State the range `read_range` really returned.** It stops at 2 MiB, so `Content-Range` comes from the length of the answer. A player asks for the rest by itself. Turn a suffix range (`bytes=-500`) into numbers with the recorded size.
- **Call `check_file` in a thread.** About 55 kinds of hostile pdf up to 24 MB were tried: the slowest took 14 to 15 s of CPU on a busy machine, and the hungriest about 480 MB. A deck of 80 screenshots in 4K took about 5 s, and 11 s in the slowest flat colour (`#2f4546`), a paper of 7 MB 1.5 s.
- **Pass `has_sound` to `mark_file_checked`,** and read it with `record.clip_has_sound`.

## Files that look fine and are refused
- **Screen recordings made in a browser** (`MediaRecorder`) and fragmented mp4 carry no length: `no_duration`.
- **An mp4 box of size 0** ("to the end of the file"): anything added to the file would count as part of it.
- **Phone photos with a second picture or maker data after the JPEG end marker:** `trailing_data`.
- **A pdf whose object streams are not plain deflate (any other filter, a chain, or decode parameters; no filter at all is fine), or an encrypted one:** an attachment could hide there. Pdfs from Chrome, pdfTeX, cairo, matplotlib, ReportLab, MuPDF, qpdf and pypdf pass. LibreOffice was not tried.

## Accepted limit (ruling of 2026-12-27)
The checks stop code from leaving **by accident**. Something hidden on purpose can get through: an archive or code in the private metadata of a picture or video, or an attachment in a pdf built by hand to fool this parser. That is like code pasted into prose: the partner chooses and approves the exact files. Do not build more for it. An ordinary pdf with an attachment, from any tool, must always be refused.

## Limits for a pdf
- **Unpacked data: 2 GiB** (`pdf_too_detailed`). One 4K picture is 25 MB unpacked, so this is about 85 of them. It is streamed, so it costs time, not memory: about 2.5 to 3 s a GiB. The advice is JPEG pictures, which are not unpacked, or two files; printing the pdf again would not help.
- **Reading dictionaries: `MAX_PDF_WORK`.** One unit is about 10 ns. Every step that takes longer than its bytes suggest is charged for it: each object, each delimiter, each word, each `#`. A 22 MB tagged pdf with nothing packed uses 190 M of the 300 M.
- **Searching what was unpacked: `MAX_PDF_SEARCH`.** Each byte is looked at once for free; every further pass, and every place where the pattern runs, is charged.
- **A flat colour repeats three bytes millions of times, and Chrome stores pictures without a predictor.** Navy `#1b2f45` spells `/E` in every pixel, `#2f4546` spells `/EF`, and `#2f2f2f` is nothing but `/`. So in pictures only whole plain names, and `/EF` with a byte that may follow it, count as a find. The full pattern runs only over object streams, which are text. Try a new search on such colours, not only on noise.

Corners that are left on purpose:
- **A name with letters written as codes** (`/Embedded#46ile`) is found in the file itself and in object streams, but not in a stream that is not recognised as one. No known tool writes it; it takes a pdf built by hand.
- **A flat colour of four bytes a pixel** (CMYK, no predictor) that spells `/EF` and then a space, a digit or `<` is refused as `pdf_too_detailed`. That is 17 colours in 4 billion, and JPEG pictures avoid it.
- **The slowest file takes about 15 s.** It fills every limit at once. This is accepted; `check_file` runs in a thread.

## Traps
- **`/Type /EmbeddedFile` is optional in a pdf**, names can be written with `#` escapes, and the list of attachments can sit inside a compressed object stream. A search of the raw bytes misses all three.
- **Never find a pdf stream by the next `stream` keyword.** A string or a comment in the dictionary can hold that word. `_object_streams` reads the dictionary to its own end. As a second layer every stream that unpacks is searched, labelled or not.
- **Limit what goes into the inflater, not only what comes out.** Streams can lie inside each other and unpack to nothing, so each start reads to the end of the file: 24 MB took minutes.
- **`httpx` logs every request URL at INFO**, which has the volume path. `volumes.py` adds a filter to the `httpx` logger that drops only its own lines.
- **An unknown-size WebM cluster ends where the next element of its own level starts**, so the walk goes on inside it. Skipping to the end would hide attachments.
- **`zipfile.is_zipfile` looks only at the last 64 KB**, and older Python 3.11 releases can raise `BadZipFile` from it.
- **`git bundle verify` reads only the header.** A cut-off bundle passes, so the pack's own SHA-1 is compared too.
- **Give byte parameters short pytest ids.** The default id prints the bytes, which was 10 MB of output for one run.
- **`httpx.MockTransport` reads the whole request body before it calls the handler**, so it cannot show an upload that stops half way. The tests use a small `AsyncBaseTransport` instead.
