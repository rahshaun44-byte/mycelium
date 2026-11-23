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


# ------------------------------------------------------------------ Solidity function ranking (solc parse-only AST)
SVM_DIR = Path.home() / ".local/share/svm"
LOW_LEVEL = {"call", "delegatecall", "staticcall", "transfer", "send", "transferFrom", "safeTransfer",
             "safeTransferFrom"}
AUTH_NAME = re.compile(r"(?i)gate|whitelist|admit|authori[sz]|allocator|sentinel|curator|owner")
_PRAGMA = re.compile(r"pragma\s+solidity\s+([^;]+);")
_VER = re.compile(r"^(\^|~|>=|<=|>|<|=)?\s*(\d+)\.(\d+)\.(\d+)$")
_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


@dataclass(frozen=True)
class Fn:
    contract: str
    name: str
    kind: str
    params: tuple[str, ...]
    visibility: str
    mutability: str
    modifiers: tuple[str, ...]
    start_line: int
    end_line: int
    node: dict

    @property
    def signature(self) -> str:
        return f"{self.name or self.kind}({','.join(self.params)})"

    @property
    def key(self) -> tuple[str, str]:
        return self.contract, self.signature


@dataclass(frozen=True)
class RankedFn:
    path: str
    contract: str
    signature: str
    priority: str               # P0..P4
    change: str                 # NEW | MODIFIED
    signals: tuple[str, ...]
    hunks: tuple[str, ...]


def _installed(svm_dir: Path) -> list[tuple[tuple[int, int, int], Path]]:
    out = []
    if svm_dir.is_dir():
        for d in svm_dir.iterdir():
            m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", d.name)
            exe = d / f"solc-{d.name}"
            if m and exe.is_file():
                out.append((tuple(int(x) for x in m.groups()), exe))
    return sorted(out)


def _satisfies(v: tuple[int, int, int], expr: str) -> bool:
    for tok in re.findall(r"(?:\^|~|>=|<=|>|<|=)?\s*\d+\.\d+\.\d+", expr):
        m = _VER.match(tok.replace(" ", ""))
        if not m:
            return False
        op, want = m.group(1) or "=", tuple(int(x) for x in m.groups()[1:])
        if op == "^":
            ok = v >= want and v[:2] == want[:2] if want[0] == 0 else v >= want and v[0] == want[0]
        elif op == "~":
            ok = v >= want and v[:2] == want[:2]
        else:
            ok = {"=": v == want, ">=": v >= want, "<=": v <= want, ">": v > want, "<": v < want}[op]
        if not ok:
            return False
    return bool(re.search(r"\d+\.\d+\.\d+", expr))


def find_solc(source: str, svm_dir: Path = SVM_DIR) -> Path | None:
    m = _PRAGMA.search(source)
    if not m:
        return None
    ok = [exe for v, exe in _installed(svm_dir) if _satisfies(v, m.group(1))]
    return ok[-1] if ok else None


def _norm_type(t: str) -> str:
    t = re.sub(r"\s+(memory|calldata|storage|payable)\b", "", t.strip())
    return re.sub(r"\b(u?int)\b", r"\g<1>256", t)


def _parse(source: str, solc: Path):
    """(functions, src->line-range mapper, state vars per contract) from solc's parse-only AST."""
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / "Source.sol"
        f.write_text(source)
        r = subprocess.run([str(solc), "--stop-after", "parsing", "--ast-compact-json", str(f)],
                           capture_output=True, text=True)
    js = [ln for ln in r.stdout.splitlines() if ln.startswith("{")]
    if r.returncode != 0 or len(js) != 1:
        first = (r.stderr.strip().splitlines() or ["no AST produced"])[0]
        raise DeltaError(f"parse failed: {first}")
    import json
    ast = json.loads(js[0])
    raw = source.encode()
    starts = [0] + [i + 1 for i, b in enumerate(raw) if b == 0x0A]

    def line_of(off: int) -> int:
        lo, hi = 0, len(starts) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if starts[mid] <= off:
                lo = mid
            else:
                hi = mid - 1
        return lo + 1

    def text(src: str) -> str:
        s, n, _ = (int(x) for x in src.split(":"))
        return raw[s:s + n].decode()

    def lines(src: str) -> tuple[int, int]:
        s, n, _ = (int(x) for x in src.split(":"))
        return line_of(s), line_of(max(s, s + n - 1))

    fns: list[Fn] = []

    def add(contract: str, n: dict) -> None:
        params = tuple(_norm_type(text(p["typeName"]["src"])) for p in n["parameters"]["parameters"])
        mods = tuple(text(m["src"]) for m in n.get("modifiers", []))
        a, b = lines(n["src"])
        fns.append(Fn(contract, n.get("name", ""), n.get("kind", "function"), params, n.get("visibility", ""),
                      n.get("stateMutability", ""), mods, a, b, n))

    for top in ast.get("nodes", []):
        if top.get("nodeType") == "ContractDefinition":
            for n in top.get("nodes", []):
                if n.get("nodeType") == "FunctionDefinition":
                    add(top["name"], n)
        elif top.get("nodeType") == "FunctionDefinition":
            add("", top)
    state_vars = {
        top["name"]: {n["name"] for n in top.get("nodes", [])
                      if n.get("nodeType") == "VariableDeclaration"}   # direct contract members are state vars;
        # parse-only ASTs leave `stateVariable` unset, so the structural rule is the reliable one.
        for top in ast.get("nodes", []) if top.get("nodeType") == "ContractDefinition"}
    return fns, lines, state_vars


def parse_functions(source: str, solc: Path) -> list[Fn]:
    return _parse(source, solc)[0]


def _walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def _leftmost_identifier(expr: dict) -> str | None:
    while expr:
        t = expr.get("nodeType")
        if t == "Identifier":
            return expr.get("name")
        expr = expr.get("baseExpression") or expr.get("expression")
        if t not in ("IndexAccess", "MemberAccess", "IndexRangeAccess"):
            return None
    return None


def _signals(fn: Fn, changed: set[int] | None, lines, state_vars: set[str]) -> tuple[str, ...]:
    found = set()
    for n in _walk(fn.node.get("body") or {}):
        if "src" not in n or "nodeType" not in n:
            continue
        if changed is not None:
            a, b = lines(n["src"])
            if not any(a <= ln <= b for ln in changed):
                continue
        t = n["nodeType"]
        if t == "Assignment" and _leftmost_identifier(n.get("leftHandSide", {})) in state_vars:
            found.add("state_write")
        if t == "UnaryOperation" and n.get("operator") in ("++", "--", "delete") \
                and _leftmost_identifier(n.get("subExpression", {})) in state_vars:
            found.add("state_write")
        if t == "RevertStatement":
            found.add("auth")
        if t == "Identifier" and (n.get("name") in ("ecrecover", "require", "revert") or AUTH_NAME.search(n.get("name", ""))):
            found.add("auth")
        if t == "MemberAccess":
            base = n.get("expression", {})
            if n.get("memberName") == "sender" and base.get("nodeType") == "Identifier" and base.get("name") == "msg":
                found.add("auth")
            if AUTH_NAME.search(n.get("memberName", "")):
                found.add("auth")
        if t == "FunctionCall":
            callee = n.get("expression", {})
            if callee.get("nodeType") == "MemberAccess" and (
                    callee.get("expression", {}).get("nodeType") == "FunctionCall" or callee.get("memberName") in LOW_LEVEL):
                found.add("external_call")
    return tuple(sorted(found))


def _priority(fn: Fn, change: str, signals: tuple[str, ...]) -> str:
    if change == "NEW" and (fn.visibility in ("external", "public") or fn.kind in ("receive", "fallback")):
        return "P0"
    if "auth" in signals or "state_write" in signals:
        return "P1"
    if "external_call" in signals:
        return "P2"
    if fn.mutability in ("view", "pure"):
        return "P3"
    return "P4"


def _hunks(repo: Path, base: str, head: str, old: str, new: str) -> list[tuple[int, int, str]]:
    """(first_new_line, last_new_line, hunk_text) for the file pair; pure deletions anchor at their new-side line."""
    paths = [old, new] if old != new else [new]
    diff = _git(repo, "diff", "-U0", RENAME_THRESHOLD, base, head, "--", *paths).stdout
    out, cur = [], None
    for line in diff.splitlines():
        m = _HUNK.match(line)
        if m:
            if cur:
                out.append(cur)
            start, count = int(m.group(1)), int(m.group(2) if m.group(2) is not None else 1)
            cur = [start, start + max(count, 1) - 1, [line]]
        elif cur is not None:
            cur[2].append(line)
    if cur:
        out.append(cur)
    return [(a, b, "\n".join(t)) for a, b, t in out]


def _show(repo: Path, commit: str, path: str) -> str:
    return _git(repo, "show", f"{commit}:{path}").stdout


def rank_file(repo: Path, base: str | None, head: str, fc: FileChange, solc_finder=find_solc
              ) -> tuple[list[RankedFn], str | None]:
    if fc.status == "DELETED":
        return [], None
    if not fc.path.endswith(".sol"):
        return [], "not a Solidity file"
    head_src = _show(repo, head, fc.path)
    solc = solc_finder(head_src)
    if solc is None:
        m = _PRAGMA.search(head_src)
        return [], f"no installed solc satisfies {m.group(1) if m else 'a missing pragma'}"
    try:
        head_fns, lines, state_vars = _parse(head_src, solc)
    except DeltaError as exc:
        return [], str(exc)

    # COPIED: never audited at this path, so matching the copy source must not hide functions.
    all_new = base is None or fc.status in ("NET_NEW", "UNRESOLVED", "IN_SCOPE", "COPIED")
    base_fns: dict = {}
    hunks: list[tuple[int, int, str]] = []
    if not all_new:
        old = fc.old_path or fc.path
        base_src = _show(repo, base, old)
        base_solc = solc_finder(base_src) or solc
        try:
            base_fns = {f.key: f for f in parse_functions(base_src, base_solc)}
        except DeltaError:
            base_fns = {}
        hunks = _hunks(repo, base, head, old, fc.path)

    ranked = []
    for fn in head_fns:
        sv = state_vars.get(fn.contract, set())
        if all_new or fn.key not in base_fns:
            change, changed_lines, fn_hunks = "NEW", None, tuple(h for a, b, h in hunks if a <= fn.end_line and b >= fn.start_line)
        else:
            touching = [(a, b, h) for a, b, h in hunks if a <= fn.end_line and b >= fn.start_line]
            if not touching and base_fns[fn.key].modifiers == fn.modifiers:
                continue
            change = "MODIFIED"
            changed_lines = {ln for a, b, _ in touching for ln in range(a, b + 1)}
            fn_hunks = tuple(h for _, _, h in touching)
        sig = _signals(fn, changed_lines, lines, sv)
        if change == "MODIFIED" and base_fns[fn.key].modifiers != fn.modifiers:
            sig = tuple(sorted(set(sig) | {"auth"}))
        ranked.append(RankedFn(fc.path, fn.contract, fn.signature, _priority(fn, change, sig), change, sig, fn_hunks))
    return sorted(ranked, key=lambda r: (r.priority, r.path, r.contract, r.signature)), None


# ------------------------------------------------------------------ manifest + output
FULL_SCOPE_MESSAGE = "Full scope (no pinned audit commit)"
MD_FOOTER = "Fuzz targets are written by a human; this file only ranks where to look."
_COUNT_KEYS = {"NET_NEW": "net_new", "MODIFIED": "modified", "DELETED": "deleted", "RENAMED": "renamed",
               "COPIED": "copied", "UNRESOLVED": "unresolved"}


def _fc_dict(fc: FileChange, reason: str | None) -> dict:
    return {"status": fc.status, "path": fc.path, "old_path": fc.old_path, "similarity": fc.similarity,
            "content_changed": fc.content_changed, "evidence": fc.evidence, "functions_unavailable": reason}


def _fn_dict(r: RankedFn) -> dict:
    return {"path": r.path, "contract": r.contract, "signature": r.signature, "priority": r.priority,
            "change": r.change, "signals": list(r.signals), "hunks": list(r.hunks)}


def build_manifest(repo: Path, audit_id: str, audited_commit: str | None, audit_report_ref: str | None,
                   pinned_ref: str, scope_paths: list[str]) -> dict:
    if not scope_paths:
        raise DeltaError("missing scope_paths: refusing to scan the whole repository")
    base, head = resolve_baseline(repo, audited_commit, pinned_ref)
    if base is None:
        tree = _git(repo, "ls-tree", "-r", "--name-only", head).stdout.splitlines()
        changes = [FileChange("IN_SCOPE", p, None, None, True, "no audited baseline recorded")
                   for p in sorted(tree) if p.endswith(".sol") and in_scope(p, scope_paths)]
    else:
        changes = classify_files(repo, base, head, scope_paths)
    files, functions = [], []
    for fc in changes:
        ranked, reason = rank_file(repo, base, head, fc)
        files.append(_fc_dict(fc, reason))
        functions += ranked
    functions.sort(key=lambda r: (r.priority, r.path, r.contract, r.signature))
    if base is None:
        counts, status, message = None, "FULL_SCOPE", FULL_SCOPE_MESSAGE
    else:
        counts = {v: 0 for v in _COUNT_KEYS.values()}
        for fc in changes:
            counts[_COUNT_KEYS[fc.status]] += 1
        status = "DELTA"
        message = f"{counts['net_new']} net-new, {counts['modified']} modified in scope since {base[:8]}"
    return {"audit_id": audit_id, "status": status, "message": message, "base": base, "head": head,
            "audit_report_ref": audit_report_ref, "scope_paths": sorted(scope_paths), "counts": counts,
            "files": files, "functions": [_fn_dict(r) for r in functions]}


def _markdown(m: dict) -> str:
    out = [f"# {m['audit_id']} unaudited delta", "", m["message"], "",
           f"- Head: `{m['head']}`", f"- Audited baseline: `{m['base']}`" if m["base"] else "- Audited baseline: none",
           f"- Audit report: {m['audit_report_ref'] or 'not recorded'}", f"- Scope: {', '.join(m['scope_paths'])}", "",
           "## Files", "", "| Status | Path | From | Content changed | Note |", "|---|---|---|---|---|"]
    for f in m["files"]:
        note = f["functions_unavailable"] or ""
        out.append(f"| {f['status']} | `{f['path']}` | {('`' + f['old_path'] + '`') if f['old_path'] else ''} "
                   f"| {'yes' if f['content_changed'] else 'no'} | {note} |")
    top = [r for r in m["functions"] if r["priority"] in ("P0", "P1", "P2")]
    rest = {p: sum(1 for r in m["functions"] if r["priority"] == p) for p in ("P3", "P4")}
    out += ["", "## Where to look (P0–P2)", "", "| Priority | Change | Path | Function | Signals |", "|---|---|---|---|---|"]
    for r in top:
        out.append(f"| {r['priority']} | {r['change']} | `{r['path']}` | `{r['contract']}.{r['signature']}` "
                   f"| {', '.join(r['signals'])} |")
    out += ["", f"Lower priority: {rest['P3']} view/pure (P3), {rest['P4']} cosmetic or event-only (P4); see the JSON.",
            "", MD_FOOTER, ""]
    return "\n".join(out)


def write_manifest(manifest: dict, out_dir: Path) -> tuple[Path, Path]:
    import json
    out_dir.mkdir(parents=True, exist_ok=True)
    jp = out_dir / f"{manifest['audit_id']}_DELTA.json"
    mp = out_dir / f"{manifest['audit_id']}_DELTA.md"
    jp.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    mp.write_text(_markdown(manifest))
    return jp, mp


def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys
    ap = argparse.ArgumentParser(description="Rank what changed in scope since the last professional audit.")
    ap.add_argument("--repo", required=True, type=Path)
    ap.add_argument("--audit-id", required=True)
    ap.add_argument("--pinned-ref", required=True)
    ap.add_argument("--scope", action="append", default=[])
    ap.add_argument("--audited-commit")
    ap.add_argument("--audit-report-ref")
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    try:
        m = build_manifest(a.repo, a.audit_id, a.audited_commit, a.audit_report_ref, a.pinned_ref, a.scope)
    except DeltaError as exc:
        print(f"[delta] {exc}", file=sys.stderr)
        return 2
    jp, mp = write_manifest(m, a.out)
    print(f"{m['message']}\n{jp}\n{mp}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
