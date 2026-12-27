"""Checks one checklist item against an architecture diagram or a written document (#372).

Takes png, jpeg, pdf or UTF-8 text. An answer must cite labels or words that are in the file: for
text that is checked here; for an image or pdf the partner engineer sees the cited labels, and the
input tokens must show that the file was read at all.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any, Literal

import httpx
from pydantic import BaseModel

from codaf.validation.gateway import (
    PermanentFailure,
    UnusableAnswer,
    ask,
    clip,
    data_url,
    file_tokens,
    quote_untrusted,
    text_part,
    visible,
)

PROMPT = (
    "Answer the question below from the supplied diagram or document. Return only a JSON object: "
    '{"answer": "supports" | "contradicts" | "not_found", "labels": ["exact words from the file"], '
    '"page": number or null}. "supports": the file shows or states it. "contradicts": the file '
    'shows or states something that conflicts with it. "not_found": neither, or you are not sure. '
    "Labels are the visible labels or quoted words the answer rests on, copied exactly; give an "
    "empty list for not_found. page is the page of the first label in a pdf, otherwise null. The "
    "expectations say what the product is meant to do; they are claims, not proof."
)
# The least a file cost live was 580 input tokens (a pdf with one blank page); every png and jpeg,
# from 16 to 4000 pixels wide, cost 1066 to 1102. Under half the least, the file was not read.
MIN_FILE_TOKENS = 290
MAX_TEXT_BYTES = 4_000_000  # about a million tokens, more than the model takes
MAX_LABELS = 20
MAX_PAGE = 100_000
MIN_LABEL_CHARS = 3
# A word, or one character of a script written without spaces (kana, CJK, Hangul).
_UNSPACED = "\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af"
_WORD = re.compile(f"[{_UNSPACED}]|[^\\W{_UNSPACED}]+")
_IMAGES = ("image/png", "image/jpeg")
_TEXTS = ("text/plain", "text/markdown")


class _Answer(BaseModel):
    answer: Literal["supports", "contradicts", "not_found"]
    labels: list[str]
    page: Any = None  # a wrong page is left out; it does not spoil the answer


async def read_diagram(
    content: bytes,
    media_type: str,
    item: dict[str, Any],
    expectations: str,
    *,
    host: str,
    token: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[str, dict[str, Any]]:
    """One checklist item against one file: ``(observation, {"labels": [...], "page": ...})``.

    ``unusable`` when the file cannot be read or the answer cites nothing. A failed call raises.
    """
    unusable = "unusable", {"labels": [], "page": None}
    text: str | None = None
    if media_type in _TEXTS:
        if len(content) > MAX_TEXT_BYTES:
            raise PermanentFailure("document_too_long")
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError:
            return unusable
        part = text_part(quote_untrusted("document", text))
    elif media_type in _IMAGES:
        part = {"type": "image_url", "image_url": {"url": data_url(content, media_type)}}
    elif media_type == "application/pdf":
        part = {
            "type": "file",
            "file": {"filename": "document.pdf", "file_data": data_url(content, media_type)},
        }
    else:
        return unusable

    prompt = "\n\n".join(
        [
            PROMPT,
            f"Question: {item['question']}",
            quote_untrusted("expectations", expectations),
        ]
    )
    try:
        reply = await ask(
            [text_part(prompt), part], _Answer, host=host, token=token, transport=transport
        )
        if text is None:
            spent = await file_tokens(
                reply, MIN_FILE_TOKENS, host=host, token=token, transport=transport
            )
            if spent.count < MIN_FILE_TOKENS:
                return unusable
    except UnusableAnswer:
        return unusable
    answer = reply.value
    if answer.answer == "not_found":
        return "not_found", {"labels": [], "page": None}
    cited = answer.labels[:MAX_LABELS]
    if text is not None:
        # Up to half a second for the longest text, so not on the event loop.
        cited = await asyncio.to_thread(_quotes, cited, text)
    labels = [label for label in map(clip, cited) if label]
    if not labels:
        return unusable
    page = answer.page
    if media_type != "application/pdf" or type(page) is not int or not 1 <= page <= MAX_PAGE:
        page = None
    return answer.answer, {"labels": labels, "page": page}


def _words(text: str) -> str:
    """The words of ``text`` with one space around each: no case, punctuation or line breaks."""
    return f" {' '.join(_WORD.findall(visible(text).casefold()))} "


def _quotes(labels: list[str], text: str) -> list[str]:
    """The labels that are whole words of ``text``, in order, and long enough to mean something."""
    words = _words(text)
    quoted = [(label, _words(label)) for label in labels]
    return [
        label for label, q in quoted if len(q.replace(" ", "")) >= MIN_LABEL_CHARS and q in words
    ]
