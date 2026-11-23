#!/usr/bin/env python3
"""
scripts/qf_audit_delta.py
=========================
Unaudited delta isolation for the QF audit pipeline.

Repository history, not file appearance, decides whether code is unaudited:
  1. git pairs moved and copied files across the WHOLE repo (-M30% -C --find-copies-harder),
  2. entries are then filtered to scope_paths (new path; old path for deletions),
  3. remaining additions get a `git log --follow` recovery pass (secondary signal only),
  4. a weak or ambiguous match is UNRESOLVED, never silently a rename.

Deterministic, local-only (never fetches), no LLM. It ranks where a human should look; it never writes or runs
security tests. Design: docs/superpowers/specs/2026-11-23-unaudited-delta-design.md
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

RENAME_THRESHOLD = "-M30%"
TRUSTED_SIMILARITY = 50          # below this, a git pairing is UNRESOLVED
_HEX = re.compile(r"^[0-9a-f]{7,40}$")


class DeltaError(RuntimeError):
    """A delta cannot be computed honestly (bad baseline, missing scope, unknown ref)."""


@dataclass(frozen=True)
class FileChange:
    status: str                 # NET_NEW | MODIFIED | DELETED | RENAMED | COPIED | UNRESOLVED
    path: str                   # new path (old path for DELETED)
    old_path: str | None
    similarity: int | None      # git's score for R/C pairings
    content_changed: bool       # separate fact from identity: a rename can also be a modification
    evidence: str


# ------------------------------------------------------------------ git helpers
def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], check=check, capture_output=True, text=True)


def _rev(repo: Path, ref: str) -> str | None:
    r = _git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False)
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def _blob(repo: Path, commit: str, path: str) -> str | None:
    r = _git(repo, "rev-parse", "--verify", "--quiet", f"{commit}:{path}", check=False)
    return r.stdout.strip() if r.returncode == 0 else None


def in_scope(path: str, scope_paths: list[str]) -> bool:
    parts = PurePosixPath(path).parts
    for s in scope_paths:
        sp = PurePosixPath(s.strip("/")).parts
        if sp and parts[: len(sp)] == sp:
            return True
    return False


# ------------------------------------------------------------------ baseline
def resolve_baseline(repo: Path, audited_commit: str | None, pinned_ref: str) -> tuple[str | None, str]:
    head = _rev(repo, pinned_ref)
    if head is None:
        raise DeltaError(f"pinned ref {pinned_ref!r} is not a commit in the local clone (fetch it first)")
    if audited_commit is None:
        return None, head
    if not _HEX.match(audited_commit.lower()):
        raise DeltaError(f"audited_commit {audited_commit!r} is not a commit hash")
    base = _rev(repo, audited_commit)
    if base is None:
        raise DeltaError(f"audited_commit {audited_commit} is not in the local clone (baseline resolution failed)")
    return base, head


# ------------------------------------------------------------------ file classification
def _name_status(repo: Path, base: str, head: str) -> list[tuple[str, int | None, str | None, str]]:
    """(letter, score, old_path, new_path) for every changed path in the repo."""
    out = _git(repo, "diff", "--name-status", "-z", RENAME_THRESHOLD, "-C", "--find-copies-harder", base, head).stdout
    toks = out.split("\0")
    entries, i = [], 0
    while i < len(toks) and toks[i]:
        code = toks[i]
        letter, score = code[0], (int(code[1:]) if code[1:].isdigit() else None)
        if letter in "RC":
            entries.append((letter, score, toks[i + 1], toks[i + 2]))
            i += 3
        else:
            entries.append((letter, score, None, toks[i + 1]))
            i += 2
    return entries


def _follow_candidates(repo: Path, base: str, head: str, path: str, claimed: set[str]) -> list[tuple[int, str]]:
    """Rename sources for `path` found by `git log --follow`: paths that exist at base, are not already the source of
    a trusted primary rename, and no longer exist at head (a source still present at head is not a rename origin)."""
    log = _git(repo, "log", "--follow", RENAME_THRESHOLD, "--format=", "--name-status",
               f"{base}..{head}", "--", path).stdout
    found = set()
    for line in log.splitlines():
        cols = line.split("\t")
        if len(cols) == 3 and cols[0].startswith("R") and cols[0][1:].isdigit():
            src = cols[1]
            if src not in claimed and _blob(repo, base, src) is not None and _blob(repo, head, src) is None:
                found.add((int(cols[0][1:]), src))
    return sorted(found, key=lambda t: (-t[0], t[1]))


def classify_files(repo: Path, base: str, head: str, scope_paths: list[str]) -> list[FileChange]:
    if not scope_paths:
        raise DeltaError("missing scope_paths: refusing to scan the whole repository")
    entries = _name_status(repo, base, head)
    deleted = [new for (letter, _, _, new) in entries if letter == "D"]
    claimed = {old for (letter, score, old, _) in entries if letter == "R" and (score or 0) >= TRUSTED_SIMILARITY}
    out: list[FileChange] = []
    for letter, score, old, new in entries:
        if letter == "D":
            if in_scope(new, scope_paths):
                out.append(FileChange("DELETED", new, None, None, True, "git: deleted"))
            continue
        if not in_scope(new, scope_paths):
            continue
        if letter in "RC":
            kind = "RENAMED" if letter == "R" else "COPIED"
            if score is None or score < TRUSTED_SIMILARITY:
                out.append(FileChange("UNRESOLVED", new, old, score, True,
                                      f"git similarity {score} < {TRUSTED_SIMILARITY} for {old} -> {new}"))
                continue
            src_blob = _blob(repo, base, old)
            twins = sorted(d for d in deleted if d != old and src_blob and _blob(repo, base, d) == src_blob)
            if twins:
                cands = ", ".join(sorted([old, *twins]))
                out.append(FileChange("UNRESOLVED", new, old, score, score < 100,
                                      f"ambiguous: identical base candidates {cands}"))
                continue
            changed = _blob(repo, base, old) != _blob(repo, head, new)
            out.append(FileChange(kind, new, old, score, changed, f"git {letter}{score:03d}: {old} -> {new}"))
        elif letter == "A":
            cands = _follow_candidates(repo, base, head, new, claimed)
            if not cands:
                out.append(FileChange("NET_NEW", new, None, None, True, "no history before the audited commit"))
            elif len(cands) == 1 and cands[0][0] >= TRUSTED_SIMILARITY:
                s, src = cands[0]
                changed = _blob(repo, base, src) != _blob(repo, head, new)
                out.append(FileChange("RENAMED", new, src, None, changed,
                                      f"recovered via git log --follow: {src} (rename commit score {s}; "
                                      f"base->head similarity not measured)"))
            else:
                names = ", ".join(f"{p} ({s}%)" for s, p in cands)
                out.append(FileChange("UNRESOLVED", new, None, None, True, f"follow candidates: {names}"))
        else:  # M, T and anything else git reports as an in-place change
            out.append(FileChange("MODIFIED", new, None, None, True, f"git: {letter}"))
    return sorted(out, key=lambda c: (c.path, c.status))
