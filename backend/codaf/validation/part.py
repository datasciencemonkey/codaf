"""The validation app's part (#394)."""

from __future__ import annotations

from codaf.part import AgentPart, Part
from codaf.validation.prompt import VALIDATION_SYSTEM_PROMPT
from codaf.validation.startup import ValidationRuntime


class ValidationAgent(AgentPart):
    """Instructions only: this app's agent has the shared tools and no other."""

    system_prompt = VALIDATION_SYSTEM_PROMPT


PART = Part(name="validation", agent=lambda _ctx: ValidationAgent(), runtime=ValidationRuntime)
