"""Which parts this app loads (#394): the one place that turns ``developer_mode`` into code.

It is the only module that imports both parts, and it imports the developer part only when
developer mode is on, so with the flag off none of that code is loaded from here.
"""

from __future__ import annotations

from typing import Any

from codaf.part import Part


def load_parts(settings: Any) -> tuple[Part, ...]:
    from codaf.validation.part import PART as VALIDATION

    if settings.developer_mode is not True:
        return (VALIDATION,)
    from codaf.developer.part import PART as DEVELOPER

    return (VALIDATION, DEVELOPER)
