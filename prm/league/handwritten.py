"""Hand-written league PRs: a TOML file of search-and-replace edits -> ``MutantLike`` items for ``run_league``.

Mutation operators make small, local bugs. A PR file lets a target ship realistic multi-file changes instead::

    [[pr]]
    id = "cursor-a"
    good = false                 # the author's intent; the hidden tests decide the outcome
    description = "..."
    [[pr.edit]]
    file = "pkg/store.py"        # relative to the target root
    old = "..."                  # must occur exactly once
    new = "..."
"""

from __future__ import annotations

import difflib
import shutil
import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from prm.config import ConfigError
from prm.league.mutate import Mutant

_IGNORE = shutil.ignore_patterns("__pycache__", ".pytest_cache", ".git")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Edit(_Strict):
    file: str = Field(min_length=1)
    old: str = Field(min_length=1)
    new: str


class HandwrittenPR(_Strict):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,60}$")
    good: bool
    description: str = Field(min_length=1)
    edit: list[Edit] = Field(min_length=1)


class PRFile(_Strict):
    pr: list[HandwrittenPR] = Field(min_length=1)


def load_prs(path: Path) -> list[HandwrittenPR]:
    try:
        prs = PRFile.model_validate(tomllib.loads(Path(path).read_text(encoding="utf-8"))).pr
    except (OSError, tomllib.TOMLDecodeError, ValidationError) as exc:
        raise ConfigError(f"{path}: {exc}") from exc
    if len({p.id for p in prs}) != len(prs):
        raise ConfigError(f"{path}: duplicate PR ids")
    return prs


def build_pr(target_dir: Path, pr: HandwrittenPR, head_dir: Path) -> Mutant:
    """Copy the target to ``head_dir``, apply the edits and return the PR with its unified diff."""
    root = Path(target_dir).resolve()
    if head_dir.exists():
        shutil.rmtree(head_dir)
    shutil.copytree(root, head_dir, ignore=_IGNORE)
    before: dict[str, str] = {}
    after: dict[str, str] = {}
    for e in pr.edit:
        path = (root / e.file).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise ConfigError(f"PR {pr.id}: no such file {e.file!r}")
        if e.file not in before:
            before[e.file] = after[e.file] = path.read_text(encoding="utf-8")
        if after[e.file].count(e.old) != 1:
            raise ConfigError(f"PR {pr.id}: `old` must occur exactly once in {e.file}")
        after[e.file] = after[e.file].replace(e.old, e.new)
    chunks = []
    for rel in sorted(after):
        (head_dir / rel).write_text(after[rel], encoding="utf-8")
        body = difflib.unified_diff(
            before[rel].splitlines(keepends=True),
            after[rel].splitlines(keepends=True),
            f"a/{rel}",
            f"b/{rel}",
        )
        chunks.append(f"diff --git a/{rel} b/{rel}\n" + "".join(body))
    kind = "benign" if pr.good else "bug"
    return Mutant(pr.id, "".join(chunks), pr.description, head_dir, kind, ("handwritten",))
