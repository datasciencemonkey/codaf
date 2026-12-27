"""Checks one checklist item against an architecture diagram or a written document (#372).

Takes png, jpeg, pdf or UTF-8 text. An answer must cite labels or words that are in the file: for
text that is checked here; for an image or pdf the partner engineer sees the cited labels.
"""

from __future__ import annotations

from typing import Any, Literal

import httpx
from pydantic import BaseModel

from codaf.validation.gateway import (
    UnusableAnswer,
    ask,
    clip,
    data_url,
    quote_untrusted,
    text_part,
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
_IMAGES = ("image/png", "image/jpeg")
_TEXTS = ("text/plain", "text/markdown")


class _Answer(BaseModel):
    answer: Literal["supports", "contradicts", "not_found"]
    labels: list[str]
    page: int | None = None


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
    except UnusableAnswer:
        return unusable
    answer = reply.value
    if answer.answer == "not_found":
        return "not_found", {"labels": [], "page": None}
    labels = [label for label in map(clip, answer.labels) if label]
    if text is not None:
        words = _words(text)
        labels = [label for label in labels if _words(label) in words]
    if not labels:
        return unusable
    page = answer.page if media_type == "application/pdf" else None
    return answer.answer, {"labels": labels, "page": page}


def _words(text: str) -> str:
    """Text without line breaks or case, so a quote matches across a wrapped line."""
    return " ".join(text.split()).casefold()
