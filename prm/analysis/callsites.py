"""Whole-file and call-site evidence for the deep trader roles, read from the PR's head tree.

A diff alone hides the bugs that matter in larger code: a change that is fine where it is made and wrong for a
caller three modules away. These helpers are language-agnostic heuristics (indentation and whole-word name
matches), read regular files inside ``head_dir`` only, and are bounded in files, bytes and hits. The text is
PR-controlled, so the caller must render it as untrusted data.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from pathlib import Path

from prm.analysis.diffparse import FileDiff
from prm.analysis.globs import matches
from prm.config import ContextSection

FILE_BYTES_MAX = 200_000
SCAN_FILES_MAX = 2_000
SYMBOLS_MAX = 20
SITES_MAX = 60
SITES_PER_SYMBOL = 12
LINE_MAX = 200
CONTEXT_LINES = 2
SKIP_DIRS = frozenset({"node_modules", "__pycache__", "venv", "dist", "build", "vendor"})

_DEF = re.compile(
    r"^(?P<indent>\s*)(?:(?:export|default|public|private|protected|static|async|pub|final|abstract)\s+)*"
    r"(?:def|class|function|func|fn|const|let|var|interface|type|struct|enum)\s+(?P<name>[A-Za-z_]\w{2,})"
)


def _read(root: Path, rel: str) -> str | None:
    """A regular text file inside ``root``, or None. A symlink that leaves the tree is not followed."""
    try:
        path = (root / rel).resolve()
        if not path.is_relative_to(root) or not path.is_file() or path.stat().st_size > FILE_BYTES_MAX:
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        return None


def read_changed_files(files: list[FileDiff], head_dir: Path, limit: int) -> str:
    """Every touched file as it looks after the PR, numbered, until ``limit`` characters are used."""
    root = Path(head_dir).resolve()
    out: list[str] = []
    used = 0
    for f in files:
        text = None if f.binary or f.new_path is None else _read(root, f.new_path)
        if text is None:
            continue
        body = "\n".join(f"{i:4d} {line}" for i, line in enumerate(text.splitlines(), 1))
        block = f"=== {f.new_path} (after the change) ===\n{body}"
        if used + len(block) > limit:
            out.append(f"=== {f.new_path}: omitted, too large ===")
            continue
        out.append(block)
        used += len(block)
    return "\n\n".join(out)


def _enclosing(lines: list[str], line_no: int) -> str | None:
    """Name of the innermost definition around 1-based ``line_no``: the nearest def-like line above it that is
    indented less than the line itself (or that is the line itself)."""
    if not 1 <= line_no <= len(lines):
        return None
    text = lines[line_no - 1]
    own = _DEF.match(text)
    if own:
        return own["name"]
    indent = len(text) - len(text.lstrip()) if text.strip() else 10_000
    for i in range(line_no - 2, -1, -1):
        m = _DEF.match(lines[i])
        if m and len(m["indent"]) < indent:
            return m["name"]
    return None


def changed_symbols(files: list[FileDiff], head_dir: Path) -> list[str]:
    """Definitions the PR adds, removes or edits the body of, in diff order. Dunder names are skipped."""
    root = Path(head_dir).resolve()
    seen: dict[str, None] = {}
    for f in files:
        if f.binary:
            continue
        text = _read(root, f.new_path) if f.new_path else None
        lines = text.splitlines() if text is not None else []
        for h in f.hunks:
            at = h.new_start
            for ln in h.lines:
                at = ln.new_no or at
                if ln.kind == " ":
                    continue
                own = _DEF.match(ln.text)
                name = own["name"] if own else _enclosing(lines, at)
                if name and not name.startswith("__"):
                    seen.setdefault(name)
    return list(seen)[:SYMBOLS_MAX]


def _source_files(root: Path, ctx: ContextSection) -> Iterator[str]:
    n = 0
    for folder, dirs, names in os.walk(root):  # does not follow directory symlinks
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(names):
            rel = (Path(folder) / name).relative_to(root).as_posix()
            if matches(rel, ctx.source_globs) and not matches(rel, ctx.test_globs):
                n += 1
                if n > SCAN_FILES_MAX:
                    return
                yield rel


def find_call_sites(files: list[FileDiff], head_dir: Path, ctx: ContextSection) -> str:
    """Where the changed definitions are used in non-test source, with a little context around each use."""
    symbols = changed_symbols(files, head_dir)
    if not symbols:
        return ""
    root = Path(head_dir).resolve()
    pattern = re.compile(r"\b(" + "|".join(map(re.escape, symbols)) + r")\b")
    hits: dict[str, list[str]] = {s: [] for s in symbols}
    total = 0
    for rel in _source_files(root, ctx):
        text = _read(root, rel)
        if text is None or not pattern.search(text):
            continue
        lines = text.splitlines()
        for i, line in enumerate(lines):
            found = pattern.search(line)
            definition = _DEF.match(line)
            if not found or (definition and definition["name"] == found[1]):
                continue
            if total >= SITES_MAX or len(hits[found[1]]) >= SITES_PER_SYMBOL:
                continue
            lo, hi = max(0, i - CONTEXT_LINES), min(len(lines), i + CONTEXT_LINES + 1)
            body = "\n".join(f"{n + 1:4d} {lines[n][:LINE_MAX]}" for n in range(lo, hi))
            hits[found[1]].append(f"{rel}:{i + 1}\n{body}")
            total += 1
    return "\n\n".join(f"## uses of {s}\n" + "\n--\n".join(h) for s, h in hits.items() if h)
