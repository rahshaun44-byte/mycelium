#!/usr/bin/env python3
"""
QF audit autopilot: runs the audit goal engine on a schedule and improves its inputs, safely.

What it does on its own, every run:
  1. Integrity preflight. Refuses to run if the engine or this file differs from the last commit, or if the
     engine's tests fail. Its rules change only through a human commit; it cannot loosen its own gate.
  2. Measures facts it can measure: for each goal with a local git clone, fetches upstream (read-only) and records
     the newest commit date touching in-scope paths (scope_last_changed). Human-only facts (US eligibility, terms
     checked, last audit date) are never guessed; set them with --set-fact.
  3. Selects through the engine's fail-closed selection_gate().
  4. Runs the selected goal's Foundry/Halmos harness inside a bubblewrap sandbox: no network, $HOME replaced by an
     empty tmpfs (so ~/.config/qf, ~/.ssh, ~/.untether, ~/.local/libexec are invisible), toolchain read-only, only
     the goal's audit_targets/<target> directory writable, plus memory/CPU/time limits. Harnesses with
     `ffi = true` in foundry.toml are refused (they can execute arbitrary commands).
  5. "Improves" by writing proposals (stale terms, facts to record, newly changed upstream scope, failed or
     refused harnesses) to docs/evidence/audits/QF_AUTOPILOT_PROPOSALS.md. It never applies them.
  6. Telegram message only when something changed (reuses qf_opportunity_watch.send_telegram).

Never: edits code or the registry, submits reports, sends transactions, or runs a goal that failed the gate.

  qf_audit_autopilot.py                 normal run (systemd timer)
  qf_audit_autopilot.py --dry-run       everything except running harnesses, writing state, or messaging
  qf_audit_autopilot.py --set-fact QF-AUDIT-009 us_eligible=true terms_checked_on=2026-11-22 last_audit_date=2026-08-31
  qf_audit_autopilot.py --show-facts
"""

from __future__ import annotations

import argparse
import fcntl
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
HOME = Path.home()
STATE_DIR = Path(os.environ.get("QF_AUTOPILOT_STATE_DIR", HOME / ".local/state/qf-audit-autopilot"))
FACTS_FILE = ROOT / "docs/evidence/audits/QF_AUDIT_FACTS.json"
PROPOSALS_FILE = ROOT / "docs/evidence/audits/QF_AUTOPILOT_PROPOSALS.md"
GUARDED_FILES = ["scripts/qf_audit_goal_engine.py", "scripts/qf_audit_autopilot.py", "scripts/qf_audit_delta.py"]
ENGINE_TESTS = ["tests/test_qf_audit_goal_engine.py", "tests/test_qf_audit_delta.py"]
HUMAN_FACTS = {"us_eligible", "terms_checked_on", "last_audit_date", "audited_commit", "audit_report_ref", "dropped"}
MACHINE_FACTS = {"scope_last_changed"}
SCOPE_PATHS = ("src", "contracts")          # in-scope paths measured for scope_last_changed
HARNESS_TIMEOUT_S = 1800

# Toolchain mounted read-only inside the sandbox; everything else under $HOME is hidden.
TOOLCHAIN_RO = [HOME / ".foundry", HOME / ".local/bin", HOME / ".local/share/svm", HOME / ".local/share/uv"]


def _load_module(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def write_private(path: Path, text: str) -> None:
    """Write a state file readable only by this user (0600), even if it already exists with looser perms."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(path, 0o600)


# ---------------------------------------------------------------- integrity
def integrity_problems(root: Path = ROOT) -> list[str]:
    """Engine and autopilot must be committed and unmodified; engine tests must pass."""
    problems = []
    for rel in GUARDED_FILES:
        tracked = subprocess.run(["git", "-C", str(root), "ls-files", "--error-unmatch", rel],
                                 capture_output=True, text=True).returncode == 0
        if not tracked:
            problems.append(f"{rel} is not committed")
            continue
        if subprocess.run(["git", "-C", str(root), "diff", "--quiet", "HEAD", "--", rel]).returncode != 0:
            problems.append(f"{rel} differs from the last commit (rules change only through a human commit)")
    if not problems:
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *ENGINE_TESTS],
                           cwd=root, capture_output=True, text=True, timeout=300)
        if r.returncode != 0:
            problems.append(f"engine tests failing: {r.stdout.strip().splitlines()[-1:]}")
    return problems


# ---------------------------------------------------------------- facts
def load_facts() -> dict[str, dict[str, Any]]:
    return json.loads(FACTS_FILE.read_text()) if FACTS_FILE.exists() else {}


def save_facts(facts: dict) -> None:
    FACTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    FACTS_FILE.write_text(json.dumps(facts, indent=2, sort_keys=True) + "\n")


def parse_fact(kv: str) -> tuple[str, Any]:
    k, _, v = kv.partition("=")
    k = k.strip()
    if k not in HUMAN_FACTS:
        raise ValueError(f"{k!r} is not a human-settable fact; allowed: {sorted(HUMAN_FACTS)}")
    if k == "audited_commit":
        if v.lower() == "null":
            return k, None
        if not re.fullmatch(r"[0-9a-f]{40}", v.lower()):
            raise ValueError("audited_commit must be a full 40-hex commit hash or null")
        return k, v.lower()
    if k == "audit_report_ref":
        if not v.strip():
            raise ValueError("audit_report_ref must name the report (or be null)")
        return k, None if v.strip().lower() == "null" else v.strip()
    if k in ("us_eligible", "dropped"):
        if v.lower() not in ("true", "false"):
            raise ValueError(f"{k} must be true or false")
        return k, v.lower() == "true"
    datetime.strptime(v, "%Y-%m-%d")  # dates only
    return k, v


def merge_facts(goal, facts: dict):
    """Overlay recorded facts on a registry goal (registry code is never edited)."""
    f = facts.get(goal.audit_id, {})
    updates = {k: v["value"] for k, v in f.items() if k in HUMAN_FACTS | MACHINE_FACTS and isinstance(v, dict)}
    return replace(goal, **updates) if updates else goal


def git_repo_for(goal) -> Path | None:
    if not goal.local_workdir:
        return None
    p = ROOT / goal.local_workdir
    while p != ROOT and p != p.parent:
        if (p / ".git").exists():
            return p
        p = p.parent
    try:
        troot = target_root(ROOT / goal.local_workdir)
        repo_slug = getattr(goal, "repo_url", "").rstrip("/").split("/")[-1]
        if repo_slug and (troot / repo_slug / ".git").exists():
            return troot / repo_slug
    except Exception:
        pass
    return None


def measure_scope_last_changed(repo: Path, offline: bool = False) -> str | None:
    """Return the newest commit date (YYYY-MM-DD) touching in-scope paths (fetches read-only unless offline)."""
    if not offline:
        subprocess.run(["git", "-C", str(repo), "fetch", "--quiet", "--depth", "200", "origin"],
                       capture_output=True, text=True, timeout=180)
    ref = "FETCH_HEAD" if (not offline and (repo / ".git" / "FETCH_HEAD").exists()) else "HEAD"
    paths = [p for p in SCOPE_PATHS if (repo / p).exists()] or ["."]
    r = subprocess.run(["git", "-C", str(repo), "log", "-1", "--format=%cs", ref, "--", *paths],
                       capture_output=True, text=True, timeout=60)
    out = r.stdout.strip()
    return out if re.fullmatch(r"\d{4}-\d{2}-\d{2}", out) else None


# ---------------------------------------------------------------- sandbox
def ffi_enabled(workdir: Path) -> bool:
    cfg = workdir / "foundry.toml"
    return cfg.exists() and re.search(r"(?m)^\s*ffi\s*=\s*true\b", cfg.read_text()) is not None


def target_root(workdir: Path) -> Path:
    """audit_targets/<target>: the only writable mount (symlinks inside a target stay inside it)."""
    rel = workdir.resolve().relative_to((ROOT / "audit_targets").resolve())
    return (ROOT / "audit_targets" / rel.parts[0]).resolve()


def sandbox_argv(cmd: list[str], workdir: Path) -> list[str]:
    troot = target_root(workdir)
    argv = ["systemd-run", "--user", "--scope", "--quiet",
            "-p", "MemoryHigh=1500M", "-p", "MemoryMax=2G", "-p", "CPUQuota=200%",
            "bwrap", "--die-with-parent", "--new-session", "--unshare-all",   # includes --unshare-net
            "--ro-bind", "/usr", "/usr", "--ro-bind", "/etc", "/etc",
            "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
            "--symlink", "usr/sbin", "/sbin",
            "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
            "--tmpfs", str(HOME)]                                                  # hide all of $HOME
    for p in TOOLCHAIN_RO:
        if p.exists():
            argv += ["--ro-bind", str(p), str(p)]
    argv += ["--bind", str(troot), str(troot), "--chdir", str(workdir.resolve()),
             "--clearenv", "--setenv", "HOME", str(HOME), "--setenv", "PATH",
             f"{HOME}/.local/bin:{HOME}/.foundry/bin:/usr/bin:/bin",
             "--setenv", "FOUNDRY_DYNAMIC_TEST_LINKING", "false", "--setenv", "FOUNDRY_OFFLINE", "true",
             "timeout", str(HARNESS_TIMEOUT_S), *cmd]
    return argv


def sandboxed_run(cmd: list[str], cwd: Path) -> dict[str, Any]:
    t0 = time.monotonic()
    p = subprocess.run(sandbox_argv(cmd, Path(cwd)), capture_output=True, text=True, check=False)
    return {"command": " ".join(cmd), "returncode": p.returncode, "elapsed_sec": round(time.monotonic() - t0, 3),
            "sandbox": "bwrap: no network, $HOME hidden, target dir only writable",
            "stdout_tail": "\n".join(p.stdout.splitlines()[-20:]), "stderr_tail": "\n".join(p.stderr.splitlines()[-10:])}


# ---------------------------------------------------------------- proposals
def build_proposals(goals, facts, blocked, run_result, refused, deltas: dict[str, str] | None = None) -> list[str]:
    out = []
    for audit_id, msg in sorted((deltas or {}).items()):
        if msg.startswith("failed: "):
            out.append(f"- **{audit_id}** delta failed: {msg[len('failed: '):]}")
        else:
            out.append(f"- **{audit_id}** delta: {msg}")
    for b in blocked:
        if str(b.get("reason", "")).startswith("dropped"):
            continue
        out.append(f"- **{b['audit_id']}** ({b['name']}): {b['reason']}. Record facts with "
                   f"`--set-fact {b['audit_id']} us_eligible=… terms_checked_on=YYYY-MM-DD last_audit_date=YYYY-MM-DD` "
                   f"after reading the program terms and audit list.")
    for g in goals:
        if getattr(g, "dropped", False):
            continue
        if git_repo_for(g) is None and not g.local_workdir:
            out.append(f"- **{g.audit_id}**: no local clone, so scope_last_changed cannot be measured; clone "
                       f"{g.repo_url} under audit_targets/ and set local_workdir in the registry (human commit).")
    for audit_id, why in refused:
        out.append(f"- **{audit_id}** harness refused: {why}. Review the harness and remove the need for it.")
    if run_result and run_result.get("status") == "FAILED_VERIFICATION":
        out.append(f"- **{run_result['audit_id']}** harness FAILED in the sandbox. Either the harness needs network "
                   f"or secrets (it must not), or it found something: read the run output in the autopilot state.")
    return out


# ---------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--offline", action="store_true", help="Measure local HEAD only without git fetch")
    ap.add_argument("--set-fact", nargs="+", metavar=("AUDIT_ID", "KEY=VALUE"))
    ap.add_argument("--show-facts", action="store_true")
    args = ap.parse_args()

    if args.show_facts:
        print(json.dumps(load_facts(), indent=2, sort_keys=True))
        return 0
    if args.set_fact:
        audit_id, *kvs = args.set_fact
        facts = load_facts()
        for kv in kvs:
            k, v = parse_fact(kv)
            facts.setdefault(audit_id, {})[k] = {"value": v, "set_by": "human", "set_at": now_iso()}
        save_facts(facts)
        print(f"facts recorded for {audit_id}: {sorted(facts[audit_id])}")
        return 0

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    lock = open(STATE_DIR / "lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("another autopilot run is in progress; exiting")
        return 0

    state_file = STATE_DIR / "state.json"
    prev = json.loads(state_file.read_text()) if state_file.exists() else {}
    messages: list[str] = []

    problems = integrity_problems()
    if problems:
        print("REFUSING TO RUN:\n  " + "\n  ".join(problems))
        if not args.dry_run and prev.get("integrity") != "refused":
            _notify(["⛔ audit autopilot refused to run:\n" + "\n".join(problems)])
            write_private(state_file, json.dumps({**prev, "integrity": "refused", "at": now_iso()}, indent=2))
        return 2

    eng = _load_module("qf_audit_goal_engine", "scripts/qf_audit_goal_engine.py")
    facts = load_facts()

    # measure what can be measured
    for g in eng.COMPLIANT_GOAL_REGISTRY:
        if facts.get(g.audit_id, {}).get("dropped", {}).get("value") is True:
            continue
        repo = git_repo_for(g)
        if not repo:
            continue
        try:
            d = measure_scope_last_changed(repo, offline=args.offline)
        except Exception as exc:  # noqa: BLE001
            print(f"[{g.audit_id}] measure failed: {exc}")
            continue
        if d:
            old = facts.get(g.audit_id, {}).get("scope_last_changed", {}).get("value")
            if old and d > old:
                messages.append(f"🆕 {g.audit_id} {g.name}: upstream in-scope code changed ({old} -> {d})")
            facts.setdefault(g.audit_id, {})["scope_last_changed"] = {"value": d, "set_by": "autopilot", "set_at": now_iso()}

    goals = [merge_facts(g, facts) for g in eng.COMPLIANT_GOAL_REGISTRY]
    eng.COMPLIANT_GOAL_REGISTRY = goals

    # unaudited delta: what changed in scope since the audited commit (local git only, deterministic)
    delta = _load_module("qf_audit_delta", "scripts/qf_audit_delta.py")
    deltas: dict[str, str] = {}
    for g in goals:
        if g.dropped:
            continue
        repo = git_repo_for(g)
        if not repo or not g.scope_paths:
            continue
        try:
            manifest = delta.build_manifest(repo, g.audit_id, g.audited_commit, g.audit_report_ref,
                                            g.pinned_ref, g.scope_paths)
        except delta.DeltaError as exc:
            deltas[g.audit_id] = f"failed: {exc}"
            continue
        deltas[g.audit_id] = manifest["message"]
        if not args.dry_run:
            delta.write_manifest(manifest, FACTS_FILE.parent)
    chosen, blocked = eng.select_next_better_goal()

    run_result, refused = None, []
    if chosen:
        prev_choice = prev.get("selected")
        if prev_choice != chosen.audit_id:
            messages.append(f"🎯 audit autopilot selected {chosen.audit_id} {chosen.name} (passed the gate)")
        workdir = ROOT / chosen.local_workdir if chosen.local_workdir else None
        if workdir is None or not workdir.exists():
            refused.append((chosen.audit_id, "no local harness; a human must write the tests"))
        elif ffi_enabled(workdir):
            refused.append((chosen.audit_id, "foundry.toml sets ffi = true (arbitrary command execution)"))
        elif not args.dry_run:
            eng.run_bounded_command = sandboxed_run
            run_result = eng.execute_goal(chosen)
            messages.append(f"🧪 {chosen.audit_id} sandboxed harness: {run_result['status']} "
                            f"({eng.review_status(chosen.audit_id)})")

    proposals = build_proposals(goals, facts, blocked, run_result, refused, deltas)
    print(f"selected: {chosen.audit_id if chosen else 'none'} | blocked: {len(blocked)} | proposals: {len(proposals)}")
    for m in messages:
        print(m)
    if args.dry_run:
        print("\n".join(proposals) or "(no proposals)")
        print("[dry-run] nothing written, no harness run, no message")
        return 0

    save_facts(facts)
    PROPOSALS_FILE.write_text("# Audit autopilot proposals\n\n_Generated " + now_iso() +
                              ". Proposals only; nothing here is applied automatically._\n\n" +
                              ("\n".join(proposals) or "No proposals.") + "\n")
    prop_digest = sorted(proposals)
    if prop_digest != prev.get("proposals"):
        messages.append(f"📝 {len(proposals)} proposal(s) updated: {PROPOSALS_FILE.relative_to(ROOT)}")
    write_private(state_file, json.dumps({"at": now_iso(), "integrity": "ok",
                                      "selected": chosen.audit_id if chosen else None,
                                      "blocked": blocked, "proposals": prop_digest,
                                      "last_run": run_result, "refused": refused}, indent=2, default=str))
    if messages:
        _notify(messages)
    return 0


def _notify(messages: list[str]) -> None:
    try:
        watch = _load_module("qf_opportunity_watch", "scripts/qf_opportunity_watch.py")
        watch.send_telegram("QuantumFlex audit autopilot\n\n" + "\n\n".join(messages))
    except Exception as exc:  # noqa: BLE001 - notification failure must not crash the run
        print(f"telegram notify failed: {exc}")


if __name__ == "__main__":
    sys.exit(main())
