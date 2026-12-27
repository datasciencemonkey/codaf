"""Text someone else wrote: what may be seen of it, and how a model is shown it."""

from __future__ import annotations

import re
import secrets
from typing import Any

_SPACES = re.compile(r"[^\S\n]+")
# Control characters (Postgres refuses NUL), lone surrogates, and the invisible and bidirectional
# ones that can make stored text read differently from what it is.
_HIDDEN = re.compile(
    "[\x00-\x09\x0b-\x1f\x7f-\x9f\xad\u061c\u180e\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff"
    "\ud800-\udfff\U000e0000-\U000e007f]"
)


def quote_untrusted(label: str, text: str) -> str:
    """Delimit supplied text. The marker is random, so the text cannot close it early."""
    marker = secrets.token_hex(8)
    return f"<<<DATA {marker} {label}>>>\n{text}\n<<<END DATA {marker}>>>"


def visible(text: str) -> str:
    """``text`` without hidden characters; tabs and the like become a space, line breaks stay."""
    return _HIDDEN.sub("", _SPACES.sub(" ", text))


def storable(value: Any) -> Any:
    """``value`` with no hidden character in any text, tabs and line breaks kept, so that it can be
    stored and reads as what it is. For evidence that must keep its spacing, such as code."""
    if isinstance(value, str):
        return "\t".join(_HIDDEN.sub("", part) for part in value.split("\t"))
    if isinstance(value, dict):
        return {key: storable(inner) for key, inner in value.items()}
    return [storable(inner) for inner in value] if isinstance(value, list | tuple) else value


def clip(text: str, limit: int = 500) -> str:
    """Model-written text as it may be stored: only visible characters, bounded length."""
    return visible(text).strip()[:limit]
