"""Classify a change to the generated contract as additive or breaking (#204).

A ``be-`` PR may carry a regenerated ``shared/openapi.json`` and ``shared/events.schema.json``
when the change is additive only; anything breaking lands first in a ``contract-`` PR
(AGENTS.md §5 rule 11). This compares both files at ``HEAD`` with their merge base on
``--base`` (default ``origin/$GITHUB_BASE_REF``, else ``origin/main``), as ``base...HEAD``.

Additive: a new path, method, response, media type or schema; a new optional field; a new
required but nullable field on a schema only the server sends (a view, an event frame); a new
optional parameter; a new enum member; a new live frame: a member at the end of a union of named
schemas (``$ref``) at the root of the events schema or under a ``text/event-stream`` media
type. A schema a client sends (a request body or
parameter, or a component one refers to) gains only optional fields. Prose (``title``,
``description``, ``examples``, ``tags``, ``info``) is not contract. Anything else is breaking,
including every difference this script does not recognise (fail closed): a removal, a type
change, a field made required or no longer required, a new constraint.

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
METHODS = frozenset({"get", "put", "post", "delete", "patch", "options", "head", "trace"})
UNIONS = frozenset({"oneOf", "anyOf"})
SSE = "text/event-stream"
_REF = "#/components/schemas/"
_KEYWORDS, _NAMES, _PATHS, _PATH_ITEM = "keywords", "names", "paths", "path item"
_MISSING = object()


class Change(NamedTuple):
    breaking: bool
    where: str
    what: str

    def __str__(self) -> str:
        return f"{self.where}: {self.what}"


def compare(old: Any, new: Any) -> list[Change]:
    """Every contract difference from ``old`` to ``new`` (OpenAPI or JSON Schema documents)."""
    return list(_Diff(_sent(old) | _sent(new)).diff(old, new, (), _KEYWORDS))


def _json(value: Any) -> str:
    # JSON equality, not Python's: 1 == True == 1.0 in Python, but not in the contract
    return json.dumps(value, sort_keys=True)


def _change(breaking: bool, at: tuple[str, ...], what: str) -> Change:
    return Change(breaking, ".".join(at), what)


def _lists(old: dict, new: dict, key: str) -> bool:
    return isinstance(old.get(key, []), list) and isinstance(new.get(key, []), list)


def _nullable(schema: dict) -> bool:
    kind = schema.get("type")
    if kind == "null" or (isinstance(kind, list) and "null" in kind):
        return True
    return any(_nullable(s) for s in (*schema.get("anyOf", ()), *schema.get("oneOf", ())))


def _frames(at: tuple[str, ...]) -> bool:
    """``at`` holds live frames: the events schema's root, or a ``text/event-stream`` item."""
    return at == () or SSE in at


def _appended_refs(old: Any, new: Any) -> bool:
    """``new`` is ``old`` plus members at its end, and every member is a bare ``$ref``: in a
    frame position (``_frames``), a new event frame (#312). A frame reaches only the listeners
    of its ``event`` name, so a client that does not know it never sees it. Anywhere else (an
    ordinary response field), or for a member removed, reordered or changed, or a type or
    ``null`` member, the generic diff decides, which fails closed."""
    if not (isinstance(old, list) and isinstance(new, list) and len(new) > len(old)):
        return False
    bare = all(
        isinstance(m, dict) and m.keys() == {"$ref"} and isinstance(m["$ref"], str) for m in new
    )
    return bare and _json(new[: len(old)]) == _json(old)


def _sent(doc: Any) -> set[str]:
    """The component schemas a client sends: reachable by ``$ref`` from a body or parameter."""
    if not isinstance(doc, dict):
        return set()
    schemas = doc.get("components", {}).get("schemas", {})
    todo: list[Any] = []
    for item in doc.get("paths", {}).values():
        todo.append(item.get("parameters"))
        for method in METHODS & item.keys():
            todo += [item[method].get("requestBody"), item[method].get("parameters")]
    sent: set[str] = set()
    while todo:
        node = todo.pop()
        if isinstance(node, list):
            todo += node
        elif isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and ref.startswith(_REF) and ref[len(_REF) :] not in sent:
                sent.add(ref[len(_REF) :])
                todo.append(schemas.get(ref[len(_REF) :]))
            todo += node.values()
    return sent


class _Diff:
    def __init__(self, sent: set[str]) -> None:
        self.sent = sent

    def sent_by_client(self, at: tuple[str, ...]) -> bool:
        """``at`` is in a request body or parameter, or in a component schema one refers to."""
        if at[:2] == ("components", "schemas"):
            return len(at) > 2 and at[2] in self.sent
        return at[:1] == ("paths",) and bool({"requestBody", "parameters"} & set(at[2:4]))

    def diff(self, old: Any, new: Any, at: tuple[str, ...], kind: str) -> Iterator[Change]:
        if _json(old) == _json(new):
            return
        if isinstance(old, dict) and isinstance(new, dict):
            if kind == _PATHS:
                yield from self.names(old, new, at, _PATH_ITEM)
            elif kind == _PATH_ITEM:
                yield from self.path_item(old, new, at)
            elif kind == _NAMES:
                yield from self.names(old, new, at, _KEYWORDS)
            else:
                yield from self.keywords(old, new, at)
        elif isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
            for i, (o, n) in enumerate(zip(old, new, strict=True)):
                yield from self.diff(o, n, (*at, str(i)), kind)
        elif isinstance(old, dict | list) or isinstance(new, dict | list):
            yield _change(True, at, "changed")
        else:
            yield _change(True, at, f"{_json(old)} -> {_json(new)}")

    def names(self, old: dict, new: dict, at: tuple[str, ...], child: str) -> Iterator[Change]:
        for name in old:
            if name not in new:
                yield _change(True, (*at, name), "removed")
        for name, value in new.items():
            if name in old:
                yield from self.diff(old[name], value, (*at, name), child)
            else:
                yield _change(False, (*at, name), "added")

    def path_item(self, old: dict, new: dict, at: tuple[str, ...]) -> Iterator[Change]:
        """Its methods are names; anything else (shared ``parameters``) is a keyword."""

        def split(item: dict, methods: bool) -> dict:
            return {k: v for k, v in item.items() if (k in METHODS) is methods}

        yield from self.names(split(old, True), split(new, True), at, _KEYWORDS)
        yield from self.keywords(split(old, False), split(new, False), at)

    def keywords(self, old: dict, new: dict, at: tuple[str, ...]) -> Iterator[Change]:
        for key in {**old, **new}:
            o, n = old.get(key, _MISSING), new.get(key, _MISSING)
            if key in PROSE or (o is not _MISSING and n is not _MISSING and _json(o) == _json(n)):
                continue
            if key == "properties":
                yield from self.properties(old, new, at)
            elif key == "required" and _lists(old, new, key):
                yield from self.required(old, new, at)
            elif key == "enum" and isinstance(o, list) and isinstance(n, list):
                yield from self.enum(o, n, (*at, key))
            elif key in UNIONS and _frames(at) and _appended_refs(o, n):
                for member in n[len(o) :]:
                    yield _change(False, (*at, key), f"added member {member['$ref']}")
            elif key == "parameters" and _lists(old, new, key):
                yield from self.parameters(old.get(key, []), new.get(key, []), (*at, key))
            elif key in NAMED:
                kind = _PATHS if key == "paths" else _NAMES
                yield from self.diff(old.get(key, {}), new.get(key, {}), (*at, key), kind)
            elif o is _MISSING or n is _MISSING:
                yield _change(True, (*at, key), "added" if o is _MISSING else "removed")
            else:
                yield from self.diff(o, n, (*at, key), _KEYWORDS)

    def properties(self, old: dict, new: dict, at: tuple[str, ...]) -> Iterator[Change]:
        before, after = old.get("properties", {}), new.get("properties", {})
        required = new.get("required", [])
        at = (*at, "properties")
        for name in before:
            if name not in after:
                yield _change(True, (*at, name), "removed")
        for name, schema in after.items():
            if name in before:
                yield from self.diff(before[name], schema, (*at, name), _KEYWORDS)
            elif name not in required:
                yield _change(False, (*at, name), "added (optional)")
            elif not _nullable(schema):
                yield _change(True, (*at, name), "added as required and non-null")
            elif self.sent_by_client(at):  # a client that leaves it out gets a 422
                yield _change(True, (*at, name), "added as required")
            else:
                yield _change(False, (*at, name), "added (nullable)")

    def required(self, old: dict, new: dict, at: tuple[str, ...]) -> Iterator[Change]:
        """Requiredness changes, except of a field added or removed (``properties`` has those)."""
        before, after = old.get("required", []), new.get("required", [])
        old_props, new_props = old.get("properties", {}), new.get("properties", {})
        for name in after:
            if name not in before and (name in old_props or name not in new_props):
                yield _change(True, (*at, "properties", name), "now required")
        for name in before:
            if name not in after and (name in new_props or name not in old_props):
                yield _change(True, (*at, "properties", name), "no longer required")

    def enum(self, old: list, new: list, at: tuple[str, ...]) -> Iterator[Change]:
        before, after = {_json(v) for v in old}, {_json(v) for v in new}
        for value in old:
            if _json(value) not in after:
                yield _change(True, at, f"removed {_json(value)}")
        for value in new:
            if _json(value) not in before:
                yield _change(False, at, f"added {_json(value)}")

    def parameters(self, old: list, new: list, at: tuple[str, ...]) -> Iterator[Change]:
        def by_key(params: list) -> dict[str, dict]:
            return {p["$ref"] if "$ref" in p else f"{p.get('name')} ({p.get('in')})": p
                    for p in params}

        before, after = by_key(old), by_key(new)
        for key in before:
            if key not in after:
                yield _change(True, (*at, key), "removed")
        for key, param in after.items():
            if key in before:
                yield from self.diff(before[key], param, (*at, key), _KEYWORDS)
            elif param.get("required") or "$ref" in param:
                yield _change(True, (*at, key), "added as required")
            else:
                yield _change(False, (*at, key), "added (optional)")


def _git(*args: str) -> str:
    return subprocess.run(  # noqa: S603
        ["git", *args],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def _at(rev: str, rel: str) -> Any:
    """The JSON document at ``rev:rel``; None only when that commit has no such path."""
    if not _git("ls-tree", "--full-tree", "--name-only", rev, "--", rel).strip():
        return None
    return json.loads(_git("show", f"{rev}:{rel}"))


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
        print(f"check_contract_compat: no breaking contract change against {args.base}")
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
