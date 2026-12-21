"""Classify a change to the generated contract as additive or breaking (#204).

A ``be-`` PR may carry a regenerated ``shared/openapi.json`` and ``shared/events.schema.json``
when the change is additive only; anything breaking lands first in a ``contract-`` PR
(AGENTS.md §5 rule 11). This compares both files at ``HEAD`` with their merge base on
``--base`` (default ``origin/$GITHUB_BASE_REF``, else ``origin/main``), as ``base...HEAD``.

Additive: a new path, method, response, media type or schema; a new field that is optional or
nullable; a new optional parameter; a new enum member. Prose (``title``, ``description``,
``examples``, ``tags``, ``info``) is not contract. Anything else is breaking, including every
difference this script does not recognise (fail closed): a removal, a type change, a field
made required or no longer required, a new constraint.

Exit 1 when anything is breaking. Standard library only: CI runs it with the runner's
``python3`` (``scripts/check_lane.py`` calls it for ``be-`` branches).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Iterator, Sequence
from typing import Any, NamedTuple

FILES = ("shared/openapi.json", "shared/events.schema.json")
PROSE = frozenset({"title", "description", "examples", "tags", "info"})
# Maps keyed by name: a new entry is additive, a removed one breaking
NAMED = frozenset({"paths", "$defs", "schemas", "responses", "content", "mapping"})
_KEYWORDS, _NAMES, _PATHS = "keywords", "names", "paths"
_MISSING = object()


class Change(NamedTuple):
    breaking: bool
    where: str
    what: str

    def __str__(self) -> str:
        return f"{self.where}: {self.what}"


def compare(old: Any, new: Any) -> list[Change]:
    """Every contract difference from ``old`` to ``new`` (OpenAPI or JSON Schema documents)."""
    return list(_diff(old, new, (), _KEYWORDS))


def _change(breaking: bool, at: tuple[str, ...], what: str) -> Change:
    return Change(breaking, ".".join(at), what)


def _diff(old: Any, new: Any, at: tuple[str, ...], kind: str) -> Iterator[Change]:
    if old == new:
        return
    if isinstance(old, dict) and isinstance(new, dict):
        if kind == _KEYWORDS:
            yield from _keywords(old, new, at)
        else:  # a path item is a map of methods; every other map holds keyword objects
            yield from _names(old, new, at, _NAMES if kind == _PATHS else _KEYWORDS)
    elif isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
        for i, (o, n) in enumerate(zip(old, new, strict=True)):
            yield from _diff(o, n, (*at, str(i)), kind)
    elif isinstance(old, dict | list) or isinstance(new, dict | list):
        yield _change(True, at, "changed")
    else:
        yield _change(True, at, f"{json.dumps(old)} -> {json.dumps(new)}")


def _names(old: dict, new: dict, at: tuple[str, ...], child: str) -> Iterator[Change]:
    for name in old:
        if name not in new:
            yield _change(True, (*at, name), "removed")
    for name, value in new.items():
        if name in old:
            yield from _diff(old[name], value, (*at, name), child)
        else:
            yield _change(False, (*at, name), "added")


def _keywords(old: dict, new: dict, at: tuple[str, ...]) -> Iterator[Change]:
    for key in {**old, **new}:
        o, n = old.get(key, _MISSING), new.get(key, _MISSING)
        if key in PROSE or o == n:
            continue
        if key == "properties":
            yield from _properties(old, new, at)
        elif key == "required" and isinstance(old.get(key, []), list) and isinstance(
            new.get(key, []), list
        ):
            yield from _required(old, new, at)
        elif key == "enum" and isinstance(o, list) and isinstance(n, list):
            yield from _enum(o, n, (*at, key))
        elif key == "parameters":
            yield from _parameters(old.get(key, []), new.get(key, []), (*at, key))
        elif key in NAMED:
            kind = _PATHS if key == "paths" else _NAMES
            yield from _diff(old.get(key, {}), new.get(key, {}), (*at, key), kind)
        elif o is _MISSING or n is _MISSING:
            yield _change(True, (*at, key), "added" if o is _MISSING else "removed")
        else:
            yield from _diff(o, n, (*at, key), _KEYWORDS)


def _nullable(schema: dict) -> bool:
    kind = schema.get("type")
    if kind == "null" or (isinstance(kind, list) and "null" in kind):
        return True
    return any(_nullable(s) for s in (*schema.get("anyOf", ()), *schema.get("oneOf", ())))


def _properties(old: dict, new: dict, at: tuple[str, ...]) -> Iterator[Change]:
    before, after = old.get("properties", {}), new.get("properties", {})
    required = new.get("required", [])
    at = (*at, "properties")
    for name in before:
        if name not in after:
            yield _change(True, (*at, name), "removed")
    for name, schema in after.items():
        if name in before:
            yield from _diff(before[name], schema, (*at, name), _KEYWORDS)
        elif name not in required:
            yield _change(False, (*at, name), "added (optional)")
        elif _nullable(schema):
            yield _change(False, (*at, name), "added (nullable)")
        else:
            yield _change(True, (*at, name), "added as required and non-null")


def _required(old: dict, new: dict, at: tuple[str, ...]) -> Iterator[Change]:
    """A field that exists on both sides and changed requiredness (new fields: ``_properties``)."""
    before, after = old.get("required", []), new.get("required", [])
    common = old.get("properties", {}).keys() & new.get("properties", {}).keys()
    for name in after:
        if name not in before and name in common:
            yield _change(True, (*at, "properties", name), "now required")
    for name in before:
        if name not in after and name in common:
            yield _change(True, (*at, "properties", name), "no longer required")


def _enum(old: list, new: list, at: tuple[str, ...]) -> Iterator[Change]:
    for value in old:
        if value not in new:
            yield _change(True, at, f"removed {json.dumps(value)}")
    for value in new:
        if value not in old:
            yield _change(False, at, f"added {json.dumps(value)}")


def _parameters(old: list, new: list, at: tuple[str, ...]) -> Iterator[Change]:
    def by_name(params: list) -> dict[str, dict]:
        return {f"{p.get('name')} ({p.get('in')})": p for p in params}

    before, after = by_name(old), by_name(new)
    for name in before:
        if name not in after:
            yield _change(True, (*at, name), "removed")
    for name, param in after.items():
        if name in before:
            yield from _diff(before[name], param, (*at, name), _KEYWORDS)
        elif param.get("required"):
            yield _change(True, (*at, name), "added as required")
        else:
            yield _change(False, (*at, name), "added (optional)")


def _git(*args: str) -> str:
    return subprocess.run(  # noqa: S603
        ["git", *args],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def _at(rev: str, rel: str) -> Any:
    """The JSON document at ``rev:rel``, or None when that commit has no such file."""
    try:
        return json.loads(_git("show", f"{rev}:{rel}"))
    except subprocess.CalledProcessError:
        return None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--base", default=f"origin/{os.environ.get('GITHUB_BASE_REF') or 'main'}"
    )
    args = parser.parse_args(argv)
    merge_base = _git("merge-base", args.base, "HEAD").strip()
    changes: list[Change] = []
    for rel in FILES:
        old, new = _at(merge_base, rel), _at("HEAD", rel)
        if old is None and new is not None:
            changes.append(Change(False, rel, "new file"))
        elif new is None and old is not None:
            changes.append(Change(True, rel, "deleted"))
        elif old is not None:
            changes += [c._replace(where=f"{rel}: {c.where}") for c in compare(old, new)]
    breaking = [c for c in changes if c.breaking]
    for change in changes:
        if not change.breaking:
            print(f"  additive: {change}")
    if not breaking:
        print(f"check_contract_compat: the contract change against {args.base} is additive")
        return 0
    print(f"check_contract_compat: breaking against {args.base}:", file=sys.stderr)
    for change in breaking:
        print(f"  breaking: {change}", file=sys.stderr)
    print(
        "A breaking contract change lands first in a contract- PR (AGENTS.md, "
        '"Two factories, one contract").',
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
