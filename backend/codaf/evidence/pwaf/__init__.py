"""The Partner AI Dev-Kit ``validate_pwaf`` checker, vendored verbatim (#181).

``validator.py`` is upstream ``mcp/tools/validator.py`` under the Databricks License
(``LICENSE.md`` and ``NOTICE.txt`` here). Pin and re-sync recipe: ``skills/partner/VENDORED.md``.
It reads every file under a directory, following symlinks, so call it only on a tree the app
built itself (``codaf.source_tree.tree``), never on a downloaded or agent-written path.
"""

from codaf.evidence.pwaf.validator import validate_pwaf

__all__ = ["validate_pwaf"]
