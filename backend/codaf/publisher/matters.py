"""What deserves a look in one update to a PR (#313, ``UpdateSummary.matters``).

Computed by the app from the changes ``BundleChecker`` read out of the bundle it checked and
pushed, plus the guardrail blocks the run folder's hook logs record for the update. Never taken
from the worker's word, and no model call: dependency manifests and lockfiles, database
migrations, CI files, deletions and blocked commands. An empty list reads "Nothing risky."

File names in a text come from the repository: the view renders them as text.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath

from codaf.github.client import FileChange

LISTED_NAMES = 3
TEXT_MAX_CHARS = 240

# Dependency manifests and lockfiles, by file name (lower case)
DEPENDENCY_FILES = frozenset(
    {
        "pyproject.toml", "setup.py", "setup.cfg", "pipfile", "pipfile.lock", "poetry.lock",
        "uv.lock", "pdm.lock", "environment.yml", "environment.yaml", "conda-lock.yml",
        "package.json", "package-lock.json", "npm-shrinkwrap.json", "yarn.lock",
        "pnpm-lock.yaml", "bun.lockb", "bun.lock", "go.mod", "go.sum", "cargo.toml",
        "cargo.lock", "gemfile", "gemfile.lock", "composer.json", "composer.lock", "pom.xml",
        "build.gradle", "build.gradle.kts", "gradle.lockfile", "mix.exs", "mix.lock",
        "packages.lock.json", "directory.packages.props",
    }
)
_REQUIREMENTS = re.compile(r"^requirements([._-][\w.-]*)?\.(txt|in)$")
# A path segment that holds migrations (Django, Alembic, Rails, Flyway, Liquibase, plain SQL)
MIGRATION_DIRS = frozenset({"migrations", "migration", "migrate", "alembic", "flyway",
                            "liquibase", "changelog"})
# CI definitions outside .github/ (which BundleChecker denies outright)
CI_FILES = frozenset(
    {
        ".gitlab-ci.yml", "jenkinsfile", "azure-pipelines.yml", ".travis.yml",
        "bitbucket-pipelines.yml", ".drone.yml", "cloudbuild.yaml", "cloudbuild.yml",
        "appveyor.yml", ".woodpecker.yml", "buildspec.yml",
    }
)
CI_DIRS = frozenset({".circleci", ".buildkite", ".gitlab", ".woodpecker", ".azure-pipelines"})


@dataclass(frozen=True, slots=True)
class Matter:
    """One ``UpdateMatter``: ``kind`` and a plain-words, app-written ``text``."""

    kind: str
    text: str


def _names(paths: Sequence[str]) -> str:
    shown = ", ".join(paths[:LISTED_NAMES])
    more = len(paths) - LISTED_NAMES
    return f"{shown} and {more} more" if more > 0 else shown


def _line(text: str) -> str:
    return text if len(text) <= TEXT_MAX_CHARS else text[: TEXT_MAX_CHARS - 1] + "…"


def _is_dependency(path: PurePosixPath) -> bool:
    name = path.name.lower()
    return name in DEPENDENCY_FILES or _REQUIREMENTS.match(name) is not None


def _is_migration(path: PurePosixPath) -> bool:
    parts = [p.lower() for p in path.parts[:-1]]
    return any(p in MIGRATION_DIRS for p in parts) or (
        "db" in parts and path.name.lower().endswith(".sql")
    )


def _is_ci(path: PurePosixPath) -> bool:
    lowered = [p.lower() for p in path.parts]
    return path.name.lower() in CI_FILES or any(p in CI_DIRS for p in lowered[:-1])


def matters_for(changes: Sequence[FileChange], *, blocked: int = 0) -> list[Matter]:
    """The update's matters, in a fixed order: dependency, migration, ci, deletion, then
    blocked_command. ``changes`` are this update's own (since the last push)."""
    deps: list[str] = []
    added_migrations: list[str] = []
    changed_migrations: list[str] = []
    ci: list[str] = []
    deleted: list[str] = []
    for change in changes:
        path = PurePosixPath(change.path)
        if change.content is None:
            deleted.append(change.path)
        if _is_dependency(path):
            deps.append(change.path)
        elif _is_migration(path):
            if change.content is not None and change.old_sha is None:
                added_migrations.append(change.path)
            else:
                changed_migrations.append(change.path)
        elif _is_ci(path):
            ci.append(change.path)
    out: list[Matter] = []
    if deps:
        out.append(Matter("dependency", _line(f"Changes dependencies: {_names(deps)}")))
    if added_migrations:
        noun = "a migration" if len(added_migrations) == 1 else "migrations"
        out.append(Matter("migration", _line(f"Adds {noun}: {_names(added_migrations)}")))
    if changed_migrations:
        noun = "a migration" if len(changed_migrations) == 1 else "migrations"
        out.append(
            Matter("migration", _line(f"Changes or removes {noun}: {_names(changed_migrations)}"))
        )
    if ci:
        out.append(Matter("ci", _line(f"Changes CI files: {_names(ci)}")))
    if deleted:
        noun = "file" if len(deleted) == 1 else "files"
        out.append(Matter("deletion", _line(f"Deletes {len(deleted)} {noun}: {_names(deleted)}")))
    if blocked > 0:
        noun = "command" if blocked == 1 else "commands"
        out.append(
            Matter("blocked_command", f"A guardrail blocked {blocked} {noun} in this update")
        )
    return out
