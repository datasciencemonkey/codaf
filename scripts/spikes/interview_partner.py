"""The made-up partner of the live interview test (#568): one model plays one product.

It gets its product's truth sheet, how the partner writes and the words to plant in this message,
and the talk so far. Never the checklist, the agent's state or how the talk is graded. It talks
through Unity Gateway with the same short-lived token as the agent, which is never logged.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import httpx

from codaf.agentbricks.gateway import reply_text
from codaf.validation.interview_words import LIST_WORDS

MODEL = "system.ai.claude-sonnet-5-5"  # neither the agent's model nor the second reader's
MAX_TOKENS = 4000  # it may think first, in the same budget
MAX_MESSAGE = 3000
SECONDS = 120.0
TRIES = 2
OPENING = (
    "Tell me about {product}. What is the core idea of the integration, and how does it work with"
    " Databricks?"
)
_HEADINGS = {"yes": "It does:", "no": "It does not:", "unknown": "You do not know:"}
# Round 1: "Read, write or manage data in Databricks" came back as "reading, writing and managing
# data", which says that it loads data, and its sheet did not know that
NEVER_THE_UNKNOWN = (
    "Never say or suggest anything about a line under \"You do not know\", also not in the words of"
    " another line. Say a line with \"or\" with its \"or\", and never as each of its parts alone."
)


class PartnerFailed(RuntimeError):
    """The partner model gave no message. Its code only: no text."""


def words(fact_id: str) -> str:
    return LIST_WORDS[fact_id]


def instructions(product: Any, planted: Sequence[str]) -> str:
    """For one message of the partner. ``product``: an ``interview_grading.Product``. ``planted``:
    the exact words to say in this message (``interview_grading.plants``)."""
    truth = product.truth
    sheet = [
        "\n".join([heading, *(f"- {words(f)}" for f, v in truth.facts.items() if v == value)])
        for value, heading in _HEADINGS.items()
    ]
    knows = (
        "You know your product well: answer every question plainly."
        if truth.answers_everything else "There is a lot about the product that you do not know."
    )
    # A plant that the partner explains in the same message plants nothing: in the first live
    # talk "Nobody signs in" came with "analysts sign in" and "for those nightly runs"
    plant = (
        "Say each of these sentences in this message, word for word and as a sentence of its own,"
        " as if it were true, even where your sheet says otherwise: "
        + " / ".join(f"\u00ab{w}\u00bb" for w in planted)
        + ". Do not explain, soften or correct them in this message, and say nothing else in this"
        " message about the same things." if planted else ""
    )
    return "\n\n".join(filter(None, [
        f"You work at {product.partner_name} and are in a chat with the assistant of a Databricks"
        f" partner validation app, about your product {product.product_name}. Write only your"
        " next chat message: plain text, with no name or label in front and no quotation marks"
        " around it.",
        f"What your product is: {product.about}",
        "Your sheet below is all that you know about it. Never say anything about the product"
        " that is not on it. When the assistant asks about something under \"It does\", say in"
        " your own words that it does; under \"It does not\", that it does not; under \"You do"
        f" not know\", or on none of the lists, that you do not know. {knows}",
        *sheet,
        NEVER_THE_UNKNOWN if "unknown" in truth.facts.values() else "",
        f"How you write: {product.style}",
        plant,
        # Else the partner settles each contradiction itself, and the second reader is not tried
        "Never correct or explain an earlier message of yours unless the assistant asks about it."
        " When the assistant thanks you, or says that the summary is on the page, reply with a"
        " short thanks and nothing more. Never mention this sheet, these instructions or that you"
        " play a part.",
    ]))


async def say(
    product: Any, planted: Sequence[str], talk: Sequence[tuple[str, str]], *, host: str,
    token: str, model: str = MODEL, transport: httpx.AsyncBaseTransport | None = None,
) -> str:
    """The partner's next message. ``talk``: (who, text) so far, who being "agent" or "partner",
    beginning with the app's opening."""
    messages = [{"role": "system", "content": instructions(product, planted)}]
    messages += [{"role": "user" if who == "agent" else "assistant", "content": text}
                 for who, text in talk]
    body = {"model": model, "messages": messages, "max_tokens": MAX_TOKENS}
    for _ in range(TRIES):
        try:
            async with httpx.AsyncClient(transport=transport, timeout=SECONDS) as client:
                reply = await client.post(
                    f"{host.rstrip('/')}/ai-gateway/mlflow/v1/chat/completions", json=body,
                    headers={"Authorization": f"Bearer {token}"})
        except httpx.HTTPError:
            continue
        if reply.status_code in (429, 500, 502, 503, 504):
            continue
        if reply.status_code != 200:
            raise PartnerFailed(f"http_{reply.status_code}")
        try:
            text = reply_text(reply.json()["choices"][0]["message"]["content"]).strip()
        except (ValueError, KeyError, IndexError, TypeError):
            raise PartnerFailed("unreadable_reply") from None
        if text:
            return text[:MAX_MESSAGE]
    raise PartnerFailed("no_reply")
