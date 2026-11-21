#!/usr/bin/env python3
"""
scripts/qf_verify_receipt.py — QuantumFlex Verification Receipt (`qf-verify`)

A receipt establishes: THIS exact source snapshot was exported into a clean environment,
THESE exact tests were executed there, and THESE were their actual results.

Design (snapshot-first):
1. Snapshot. The working tree of `--repo` (tracked changes + untracked, non-ignored files) is
   captured into a git tree using a TEMPORARY index and a TEMPORARY object directory. The
   user's real index, object store and working tree are never written. Python bytecode
   (`__pycache__/`, `*.pyc`, `*.pyo`) is excluded, so crafted bytecode can't stand in for source.
2. Export. The snapshot is exported into a fresh temporary directory. Its content digest
   (`snapshot-sha256`, over every path, mode and file hash) and git tree id are recorded, and a
   deterministic tar of it is written next to the evidence so others can reconstruct it.
3. Execute. `--test-cmd` runs ONLY inside that export, never in the repo, with a controlled
   environment (no inherited PYTEST_ADDOPTS/PYTHONPATH/tokens; fresh HOME and TMPDIR).
   Where bubblewrap is available (Linux) it runs in an OS sandbox: no network, /home, /root,
   /tmp and /run/user hidden (only the toolchain paths it needs are re-exposed read-only),
   and a private PID namespace, so every process the tests start dies with the run.
   Without bubblewrap the receipt says isolation is NONE (environment-only); a temporary
   directory is not a sandbox.
4. Evidence. Test Status comes ONLY from that run (exit code + final summary line); manual
   summaries are rejected. Evidence records snapshot, command, environment, isolation, exit
   code, duration, full output and hashes. It can be Ed25519-signed and re-checked by anyone
   with `--verify-evidence` (which rebuilds the snapshot from the tar and can re-run it).

Limits (stated, not hidden): the git/gh refusal is a secondary tripwire, not the boundary;
the sandbox is. A target repo can still forge its own runner output on a run, which only an
independent re-run can expose. "Independent verification" is never claimed by this tool.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import platform
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

OPERATOR_HANDLE = "@rahshaun44-byte"
OPERATOR_LABEL = "QuantumFlex Deterministic Verification"

FULL_COMMIT_SHA_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
RECEIPT_HANDLE_RE = re.compile(r"`(qf-verify:[0-9a-f]{16})`")
RECEIPT_SHA256_RE = re.compile(r"`sha256:([0-9a-f]{64})`")
RECEIPT_UPSTREAM_COMMIT_RE = re.compile(r"upstream\s+`([0-9a-f]{40}|[0-9a-f]{64})`")
RECEIPT_EVIDENCE_RE = re.compile(r"`evidence-sha256:([0-9a-f]{64})`")

EVIDENCE_SCHEMA = "qf-verify-evidence/4"
SNAPSHOT_FORMAT = b"qf-verify-snapshot/1\n"
BINDING_FORMAT = b"qf-verify-binding/1\n"
SIGNATURE_SCHEMA = "qf-verify-evidence-sig/1"
# Domain separation: a qf-verify evidence signature can't be replayed as any other signed object.
SIGNATURE_CONTEXT = b"qf-verify-evidence-sig/1\n"

STATUS_PASS = "PASS"
STATUS_FAIL = "FAIL"
STATUS_ERROR = "ERROR"
STATUS_INCOMPLETE = "INCOMPLETE"
STATUS_NOT_VERIFIED = "NOT_VERIFIED"

ISOLATION_BWRAP = "bwrap"
ISOLATION_NONE = "none"
DEFAULT_TEST_TIMEOUT_S = 1800.0

STATIC_RECEIPT_TEMPLATE = f"""### Verification Receipt (`qf-verify`)
- **Operator:** `{OPERATOR_HANDLE}` ({OPERATOR_LABEL})
- **Scope:** template only — nothing has been run or checked
- **ASTGuard Check:** `NOT RUN` — template only
- **Test Status:** `NOT_VERIFIED` — template only; generate a real receipt with `--test-cmd`
- **Human Review:** PENDING
- **AI Assistance Disclosure:** Local/gated synthesis used for draft patch; NOT verified by a passing test run"""


# ── git plumbing (never writes the user's index, objects or working tree) ─────

# Config overrides for every git call: no fsmonitor/hook programs, no machine-global ignore
# file, no auto-gc/maintenance.
_SAFE_GIT_CONFIG = [
    "-c", "core.fsmonitor=false",
    "-c", "core.hooksPath=/dev/null",
    "-c", "core.excludesFile=",
    "-c", "core.untrackedCache=false",
    "-c", "gc.auto=0",
    "-c", "maintenance.auto=false",
]
_GIT_LOCATION_VARS = (
    "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_COMMON_DIR", "GIT_NAMESPACE",
)


def _git(
    args: list[str],
    cwd: Path | None = None,
    extra_env: dict[str, str] | None = None,
    input_bytes: bytes | None = None,
    isolated_config: bool = False,
) -> bytes:
    env = {k: v for k, v in os.environ.items() if k not in _GIT_LOCATION_VARS}
    env["GIT_TERMINAL_PROMPT"] = "0"
    if isolated_config:
        env["GIT_CONFIG_NOSYSTEM"] = "1"
        env["GIT_CONFIG_GLOBAL"] = os.devnull
    env.update(extra_env or {})
    cmd = ["git", *_SAFE_GIT_CONFIG]
    if cwd is not None:
        cmd += ["-C", str(cwd)]
    proc = subprocess.run(cmd + args, input=input_bytes, capture_output=True, env=env, check=False)
    if proc.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(args[:2])} failed: {proc.stderr.decode('utf-8', 'replace').strip()}"
        )
    return proc.stdout


def _git_text(args: list[str], cwd: Path | None = None, **kw) -> str:
    return _git(args, cwd=cwd, **kw).decode("utf-8", "surrogateescape").strip()


def _is_excluded_bytecode(rel: str) -> bool:
    return "__pycache__" in Path(rel).parts or rel.endswith((".pyc", ".pyo"))


def _walk_entries(root: Path) -> list[str]:
    """Relative paths of every regular file and symlink (symlinked dirs are not followed)."""
    paths: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        for name in list(dirnames):
            if os.path.islink(os.path.join(dirpath, name)):
                dirnames.remove(name)
                filenames.append(name)
        paths += [os.path.relpath(os.path.join(dirpath, n), root).replace(os.sep, "/") for n in filenames]
    return sorted(paths, key=lambda p: p.encode("utf-8", "surrogateescape"))


def manifest_digest(root: Path) -> tuple[str, int]:
    """Content digest of a directory: every regular file and symlink, with its path, kind,
    mode (644/755) and SHA-256 (symlinks: their target). Directories carry no content."""
    lines: list[str] = []
    paths = _walk_entries(root)
    for rel in paths:
        full = root / rel
        if full.is_symlink():
            target = os.readlink(full).encode("utf-8", "surrogateescape")
            lines.append(f"link 120000 {hashlib.sha256(target).hexdigest()} {json.dumps(rel)}\n")
        else:
            mode = "755" if full.stat().st_mode & 0o111 else "644"
            h = hashlib.sha256()
            with open(full, "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            lines.append(f"file {mode} {h.hexdigest()} {json.dumps(rel)}\n")
    digest = hashlib.sha256(SNAPSHOT_FORMAT + "".join(lines).encode("utf-8"))
    return digest.hexdigest(), len(paths)


def binding_digest(upstream_commit: str, tree: str, snapshot_sha256: str) -> str:
    payload = f"upstream:{upstream_commit}\ntree:{tree}\nsnapshot:{snapshot_sha256}\n".encode("utf-8")
    return hashlib.sha256(BINDING_FORMAT + payload).hexdigest()


def build_snapshot(repo_path: Path, base_ref: str, work: Path) -> dict[str, object]:
    """Captures the working tree of `repo_path` into a git tree using a temporary index and
    object directory under `work`, exports it to `work/src`, and returns its identity."""
    top = Path(_git_text(["rev-parse", "--show-toplevel"], cwd=repo_path))
    base = _git_text(["rev-parse", "--verify", f"{base_ref}^{{commit}}"], cwd=top).lower()
    if not FULL_COMMIT_SHA_RE.match(base):
        raise RuntimeError(f"Resolved base ref {base_ref} is not a full commit id: {base!r}")
    object_format = _git_text(["rev-parse", "--show-object-format"], cwd=top) or "sha1"
    repo_objects = Path(_git_text(["rev-parse", "--git-path", "objects"], cwd=top))
    if not repo_objects.is_absolute():
        repo_objects = (top / repo_objects).resolve()

    work.mkdir(parents=True, exist_ok=True)
    objdir = work / "objects"
    objdir.mkdir()
    env = {
        "GIT_INDEX_FILE": str(work / "index"),
        "GIT_OBJECT_DIRECTORY": str(objdir),  # new objects land here, never in the repo
        "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(repo_objects),  # read-only access to history
    }
    _git(["read-tree", base], cwd=top, extra_env=env)
    _git(["add", "-A", "--", "."], cwd=top, extra_env=env)
    listed = _git(["ls-files", "-z"], cwd=top, extra_env=env).decode("utf-8", "surrogateescape").split("\0")
    excluded = sorted(p for p in listed if p and _is_excluded_bytecode(p))
    if excluded:
        _git(["update-index", "--force-remove", "-z", "--stdin"], cwd=top, extra_env=env,
             input_bytes=("\0".join(excluded) + "\0").encode("utf-8", "surrogateescape"))
    tree = _git_text(["write-tree"], cwd=top, extra_env=env)
    base_tree = _git_text(["rev-parse", f"{base}^{{tree}}"], cwd=top, extra_env=env)
    diff = _git(["diff-tree", "-r", "-p", "--no-color", "--no-ext-diff", base_tree, tree], cwd=top, extra_env=env)
    numstat = _git_text(["diff-tree", "-r", "--numstat", base_tree, tree], cwd=top, extra_env=env)

    export = work / "src"
    export.mkdir()
    _git(["checkout-index", "-a", "-f", f"--prefix={export}/"], cwd=top, extra_env=env)
    snapshot_sha256, files = manifest_digest(export)
    digest = binding_digest(base, tree, snapshot_sha256)
    return {
        "upstream_commit": base,
        "base_commit": base[:7],
        "object_format": object_format,
        "tree": tree,
        "base_tree": base_tree,
        "snapshot_sha256": snapshot_sha256,
        "files": files,
        "excluded_bytecode": excluded,
        "changed_files": len([ln for ln in numstat.splitlines() if ln.strip()]),
        "diff_sha256": hashlib.sha256(diff.replace(b"\r\n", b"\n")).hexdigest(),
        "sha256": digest,
        "handle": f"qf-verify:{digest[:16]}",
        "export": str(export),
    }


def _rmtree(path: Path) -> None:
    def _fix(func, p, _exc):  # tests may leave read-only dirs behind
        try:
            os.chmod(p, stat.S_IRWXU)
            func(p)
        except OSError:
            pass

    shutil.rmtree(path, onexc=_fix)


def compute_patch_sha256(repo_path: Path, base_ref: str = "HEAD") -> dict[str, object]:
    """Snapshot identity of `repo_path`'s working tree (no export kept)."""
    work = Path(tempfile.mkdtemp(prefix="qf-verify-snap-"))
    try:
        meta = build_snapshot(repo_path, base_ref, work / "snap")
        meta.pop("export", None)
        return meta
    finally:
        _rmtree(work)


def tree_id_of_directory(root: Path, object_format: str, work: Path) -> str:
    """Git tree id of a directory, built in a throwaway bare repo with neutral config."""
    gitdir = work / "rebuild.git"
    _git(["init", "-q", "--bare", f"--object-format={object_format}", str(gitdir)], isolated_config=True)
    env = {"GIT_DIR": str(gitdir), "GIT_WORK_TREE": str(root), "GIT_INDEX_FILE": str(work / "rebuild.index")}
    _git(["add", "-A", "-f", "--", "."], cwd=root, extra_env=env, isolated_config=True)
    return _git_text(["write-tree"], cwd=root, extra_env=env, isolated_config=True)


def write_snapshot_archive(root: Path) -> bytes:
    """Deterministic tar of the export: sorted entries, zero mtimes and owners."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for rel in _walk_entries(root):
            full = root / rel
            info = tarfile.TarInfo(rel)
            info.mtime = 0
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            if full.is_symlink():
                info.type = tarfile.SYMTYPE
                info.linkname = os.readlink(full)
                info.mode = 0o777
                tar.addfile(info)
            else:
                data = full.read_bytes()
                info.size = len(data)
                info.mode = 0o755 if full.stat().st_mode & 0o111 else 0o644
                tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def extract_snapshot_archive(archive: bytes, dest: Path) -> None:
    """Extracts with tarfile's 'data' filter (no absolute paths, no escaping links/paths)."""
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r") as tar:
        tar.extractall(dest, filter="data")


# ── Test execution ─────────────────────────────────────────────────────────────

# "12 passed", "1 failed", "3 errors", "2 skipped" (pytest); "4 passed; 0 failed; 1 skipped" (forge)
_COUNT_RE = re.compile(
    r"\b(\d+)\s+(?:tests?\s+)?(passed|failed|errors?|skipped|xfailed|xpassed|deselected)\b",
    re.IGNORECASE,
)
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _final_summary_line(text: str) -> str | None:
    for line in reversed(_ANSI_RE.sub("", text).splitlines()):
        if _COUNT_RE.search(line):
            return line
    return None


def parse_test_counts(stdout: str, stderr: str = "") -> dict[str, int]:
    """Counts from the runner's FINAL summary line only (pytest and forge both print it last):
    the last matching line of stdout, or of stderr if stdout has none."""
    line = _final_summary_line(stdout) or _final_summary_line(stderr) or ""
    found: dict[str, int] = {}
    for number, kind in _COUNT_RE.findall(line):
        kind = kind.lower()
        found["errors" if kind in ("error", "errors") else kind] = int(number)
    return {
        "passed": found.get("passed", 0),
        # A non-strict xpass doesn't fail pytest; a strict one is already reported as "failed".
        "failed": found.get("failed", 0),
        "errors": found.get("errors", 0),
        "skipped": found.get("skipped", 0) + found.get("xfailed", 0) + found.get("deselected", 0),
    }


def classify_test_run(
    exit_code: int | None,
    counts: dict[str, int],
    timed_out: bool = False,
    launch_error: str | None = None,
) -> tuple[str, str]:
    """Fail-closed status. PASS requires a clean exit AND at least one observed passing test
    AND zero observed failures/errors. Anything else is not a pass."""
    if launch_error is not None:
        return STATUS_ERROR, f"test command could not be started: {launch_error}"
    if timed_out:
        return STATUS_INCOMPLETE, "test command timed out and was killed"
    if exit_code is None:
        return STATUS_ERROR, "test command produced no exit status"
    if exit_code < 0:
        return STATUS_ERROR, f"test command killed by signal {-exit_code}"
    if counts["failed"] or counts["errors"]:
        return STATUS_FAIL, f"exit {exit_code}; {counts['failed']} failed, {counts['errors']} error(s)"
    if exit_code == 5:  # pytest: no tests collected
        return STATUS_NOT_VERIFIED, "exit 5: no tests were collected"
    if exit_code != 0:
        return STATUS_ERROR, f"exit {exit_code} with no failing test reported (runner crashed or usage error)"
    if counts["passed"] <= 0:
        return STATUS_NOT_VERIFIED, "exit 0 but no passing tests were observed in the output"
    return STATUS_PASS, f"exit 0; {counts['passed']} passed, {counts['skipped']} skipped"


# Secondary tripwire only: the sandbox (no credentials, no network, no repo) is the boundary.
_REFUSED_EXECUTABLES = {"git", "gh"}
_SHELL_META = re.compile(r"[\s;&|`$()]")
_WORD_GIT = re.compile(r"(?<![\w.-])(?:[^\s;&|`$()]*/)?(?:git|gh)(?![\w.-])")


def _refuse_publishing_commands(test_argv: list[str]) -> None:
    """Refuses any argv token that is git/gh, and any shell-ish token that mentions git/gh as a
    word. Deliberately strict (`-k git` is refused too — use `-k test_git`)."""
    for token in test_argv:
        if Path(token).name in _REFUSED_EXECUTABLES or (_SHELL_META.search(token) and _WORD_GIT.search(token)):
            raise ValueError(f"refusing to run a test command that invokes git/gh: {token!r}")


# Variables that could select tests, inject code from outside the snapshot, or carry secrets.
_REFUSED_PASS_ENV = re.compile(
    r"^(?:PYTEST_|PYTHON|LD_|DYLD_|GIT_|GH_|SSH_|COV_|COVERAGE_)|TOKEN|SECRET|PASSW|CREDENTIAL|"
    r"(?:^|_)KEY$|APIKEY|API_KEY|AUTH",
    re.IGNORECASE,
)


def controlled_env(sandbox_root: Path, pass_env: list[str]) -> tuple[dict[str, str], dict[str, str]]:
    """The test environment. Nothing is inherited except PATH and explicitly passed names.
    Returns (env, record) where record redacts passed-through values to their SHA-256."""
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": str(sandbox_root / "home"),
        "TMPDIR": str(sandbox_root / "tmp"),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
        "PYTHONHASHSEED": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CEILING_DIRECTORIES": str(sandbox_root),
    }
    record = dict(env)
    for name in pass_env:
        if _REFUSED_PASS_ENV.search(name):
            raise ValueError(
                f"refusing to pass {name} into the test environment (test selection, code injection or secret)"
            )
        if name in os.environ:
            env[name] = os.environ[name]
            record[name] = "sha256:" + hashlib.sha256(os.environ[name].encode("utf-8", "surrogateescape")).hexdigest()
    return env, record


def bwrap_version() -> str | None:
    """bubblewrap version if it is installed AND can create the namespaces we need here."""
    exe = shutil.which("bwrap")
    if not exe:
        return None
    try:
        probe = subprocess.run(
            [exe, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--unshare-net",
             "--unshare-pid", "--die-with-parent", "--", "true"],
            capture_output=True, timeout=20, check=False,
        )
        if probe.returncode != 0:
            return None
        ver = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=10, check=False)
        return ver.stdout.strip() or "bubblewrap"
    except (OSError, subprocess.SubprocessError):
        return None


_HIDDEN_ROOTS = ("/home", "/root", "/tmp", "/var/tmp", "/run/user", "/mnt", "/media")


def _python_prefixes(python: str) -> list[str]:
    try:
        out = subprocess.run(
            [python, "-I", "-c",
             "import json,sys;print(json.dumps(sorted({sys.prefix,sys.base_prefix,sys.exec_prefix,sys.base_exec_prefix})))"],
            capture_output=True, text=True, timeout=30, check=False,
        ).stdout
        return [p for p in json.loads(out or "[]") if isinstance(p, str)]
    except (OSError, subprocess.SubprocessError, ValueError):
        return []


def toolchain_paths(test_argv: list[str], extra: list[str]) -> list[str]:
    """Read-only paths the sandbox re-exposes: the command's own directory and, for Python
    (direct or via a script's shebang), its interpreter prefixes. Plus `--expose` paths."""
    paths: set[str] = {os.path.realpath(p) for p in extra}
    exe = shutil.which(test_argv[0]) if test_argv else None
    pythons: list[str] = []
    if exe:
        paths.update({os.path.dirname(os.path.abspath(exe)), os.path.dirname(os.path.realpath(exe))})
        if Path(exe).name.startswith("python"):
            pythons.append(exe)
        else:
            try:
                with open(exe, "rb") as fh:
                    first = fh.readline(512).decode("utf-8", "replace")
                if first.startswith("#!"):
                    interp = first[2:].strip().split()
                    if interp:
                        target = interp[1] if Path(interp[0]).name == "env" and len(interp) > 1 else interp[0]
                        target = shutil.which(target) or target
                        if Path(target).name.startswith("python"):
                            pythons.append(target)
            except OSError:
                pass
    for py in pythons:
        for pref in _python_prefixes(py):
            paths.update({pref, os.path.realpath(pref)})
        paths.update({os.path.dirname(os.path.abspath(py)), os.path.dirname(os.path.realpath(py))})
    return sorted(p for p in paths if os.path.exists(p))


def _bwrap_argv(
    bwrap: str, sandbox_root: Path, cwd: Path, env: dict[str, str], test_argv: list[str],
    exposed: list[str], allow_network: bool,
) -> list[str]:
    argv = [bwrap, "--die-with-parent", "--new-session", "--unshare-pid", "--unshare-ipc", "--unshare-uts"]
    if not allow_network:
        argv.append("--unshare-net")
    argv += ["--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc"]
    for root in _HIDDEN_ROOTS:
        if os.path.isdir(root):
            argv += ["--tmpfs", root]
    for path in exposed:
        argv += ["--ro-bind", path, path]
    argv += ["--bind", str(sandbox_root), str(sandbox_root), "--chdir", str(cwd), "--clearenv"]
    for key, value in env.items():
        argv += ["--setenv", key, value]
    return argv + ["--", *test_argv]


def _wait_unreaped(proc: subprocess.Popen, timeout_s: float) -> tuple[bool, bool]:
    """Polls until the child exits or the timeout passes. Returns (exited, reaped). With
    os.waitid(WNOWAIT) (Linux) the exited child stays a zombie, so its PID — our process-group
    id — can't be reused before we kill the group. Elsewhere (macOS) poll() reaps it."""
    deadline = time.monotonic() + timeout_s
    can_peek = hasattr(os, "waitid") and hasattr(os, "WNOWAIT") and hasattr(os, "P_PID")
    while True:
        if can_peek:
            try:
                if os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None:
                    return True, False
            except ChildProcessError:
                return True, True
        elif proc.poll() is not None:
            return True, True
        if time.monotonic() >= deadline:
            return False, False
        time.sleep(0.05)


def _tool_versions() -> dict[str, str]:
    versions = {"python": platform.python_version(), "platform": platform.platform()}
    try:
        versions["git"] = subprocess.run(["git", "--version"], capture_output=True, text=True,
                                         check=False, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        versions["git"] = "unavailable"
    return versions


def run_test_command(
    test_argv: list[str],
    export_dir: Path,
    sandbox_root: Path,
    timeout_s: float = DEFAULT_TEST_TIMEOUT_S,
    isolation: str = ISOLATION_NONE,
    allow_network: bool = False,
    expose: list[str] | None = None,
    pass_env: list[str] | None = None,
) -> dict[str, object]:
    """Runs the test command (no shell) inside `export_dir` and records what really happened."""
    if not test_argv:
        raise ValueError("empty test command")
    _refuse_publishing_commands(test_argv)
    for sub in ("home", "tmp"):
        (sandbox_root / sub).mkdir(parents=True, exist_ok=True)
    env, env_record = controlled_env(sandbox_root, pass_env or [])

    launch_error: str | None = None
    argv0 = test_argv[0]
    if "/" in argv0 and not os.path.isabs(argv0):
        candidate = (export_dir / argv0).resolve()
        found = str(candidate) if os.access(candidate, os.X_OK) else None
    else:
        found = shutil.which(argv0, path=env["PATH"])
    if not found:
        launch_error = f"FileNotFoundError: {argv0!r} not found"

    isolation_record: dict[str, object] = {
        "mode": isolation,
        "network": allow_network if isolation == ISOLATION_BWRAP else True,
    }
    cmd = list(test_argv)
    popen_env = env
    if isolation == ISOLATION_BWRAP and launch_error is None:
        bwrap = shutil.which("bwrap")
        if not bwrap:
            raise ValueError("bubblewrap isolation requested but bwrap is not installed")
        exposed = toolchain_paths(test_argv, expose or [])
        cmd = _bwrap_argv(bwrap, sandbox_root, export_dir, env, test_argv, exposed, allow_network)
        popen_env = {"PATH": env["PATH"]}
        isolation_record.update({"hidden": [r for r in _HIDDEN_ROOTS if os.path.isdir(r)], "exposed_read_only": exposed})

    started = datetime.now(timezone.utc)
    t0 = time.monotonic()
    exit_code: int | None = None
    timed_out = False
    # Output goes to temp files, not pipes, so a leftover process can never block us on EOF.
    with tempfile.TemporaryFile() as out_f, tempfile.TemporaryFile() as err_f:
        if launch_error is None:
            try:
                proc = subprocess.Popen(
                    cmd, cwd=str(export_dir), env=popen_env, stdin=subprocess.DEVNULL,
                    stdout=out_f, stderr=err_f, start_new_session=True,
                )
            except OSError as exc:
                launch_error = f"{type(exc).__name__}: {exc}"
            else:
                exited, _reaped = _wait_unreaped(proc, timeout_s)
                timed_out = not exited
                # Kill whatever is left in the group. Linux: the leader is still unreaped, so the
                # group id can't have been reused. macOS fallback: it was reaped; a reused-PID race
                # is theoretically possible in that tiny window (documented limitation).
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
                try:
                    exit_code = proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    exit_code = None
        out_f.seek(0)
        err_f.seek(0)
        stdout = out_f.read().decode("utf-8", errors="replace")
        stderr = err_f.read().decode("utf-8", errors="replace")
    duration = time.monotonic() - t0

    counts = parse_test_counts(stdout, stderr)
    status, reason = classify_test_run(exit_code, counts, timed_out=timed_out, launch_error=launch_error)
    return {
        "status": status,
        "reason": reason,
        "command": list(test_argv),
        "exit_code": exit_code,
        "timed_out": timed_out,
        "timeout_s": timeout_s,
        "counts": counts,
        "duration_s": round(duration, 3),
        "started_utc": started.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "stdout_sha256": hashlib.sha256(stdout.encode("utf-8")).hexdigest(),
        "stderr_sha256": hashlib.sha256(stderr.encode("utf-8")).hexdigest(),
        "launch_error": launch_error,
        "stdout": stdout,
        "stderr": stderr,
        "environment": env_record,
        "isolation": isolation_record,
        "tool_versions": _tool_versions(),
    }


def resolve_isolation(requested: str) -> tuple[str, str | None]:
    """auto → bwrap if it works here, else none. Returns (mode, bwrap_version)."""
    version = bwrap_version() if requested in ("auto", ISOLATION_BWRAP) else None
    if requested == ISOLATION_BWRAP and version is None:
        raise ValueError("--isolation bwrap requested but bubblewrap is unavailable or cannot create namespaces here")
    if requested == "auto":
        return (ISOLATION_BWRAP, version) if version else (ISOLATION_NONE, None)
    return requested, version


# ── ASTGuard (unchanged) ───────────────────────────────────────────────────────


def verify_test_files_with_ast_guard(
    test_files: list[Path],
    target_component: str,
) -> list[dict[str, str | int | bool]]:
    """Runs frozen QuantumFlex `ASTGuard` read-only over target test files."""
    from mcp_layer.ast_guard import ASTGuard

    guard = ASTGuard()
    results: list[dict[str, str | int | bool]] = []
    for path in test_files:
        source = path.read_text(encoding="utf-8")
        verdict = guard.validate_test_code(source, target_component_name=target_component)
        results.append(
            {
                "file": str(path),
                "valid": verdict.valid,
                "test_count": verdict.test_function_count,
                "violation": verdict.violation_type or "",
                "reason": verdict.reason,
            }
        )
    return results


# ── Receipt rendering ─────────────────────────────────────────────────────────


def _isolation_text(isolation: object) -> str:
    if isinstance(isolation, dict) and isolation.get("mode") == ISOLATION_BWRAP:
        net = "network ON" if isolation.get("network") else "no network"
        return f"`bwrap` sandbox ({net}, private /home /tmp, PID namespace)"
    return "`NONE` — environment-only (no OS sandbox)"


def receipt_test_lines(test_run: dict[str, object] | None) -> tuple[str, str | None]:
    """The Test Status and Test Evidence lines, used both to render receipts and to check
    that a published receipt still says what its evidence says."""
    if test_run is None:
        return f"- **Test Status:** `{STATUS_NOT_VERIFIED}` — no test command was executed for this receipt", None
    counts = test_run["counts"]
    versions = test_run["tool_versions"]
    command = test_run["command"]
    if not isinstance(counts, dict) or not isinstance(versions, dict) or not isinstance(command, list):
        raise TypeError("test run has malformed counts, tool_versions or command")
    status_line = (
        f"- **Test Status:** `{test_run['status']}` — {test_run['reason']} "
        f"(`{counts['passed']}` passed, `{counts['failed']}` failed, "
        f"`{counts['errors']}` error(s), `{counts['skipped']}` skipped)"
    )
    cmd = " ".join(shlex.quote(str(a)) for a in command)
    evidence_line = (
        f"- **Test Evidence:** command `{cmd}` | exit `{test_run['exit_code']}` | `{test_run['duration_s']}s` | "
        f"started `{test_run['started_utc']}` | stdout `sha256:{test_run['stdout_sha256']}` | "
        f"stderr `sha256:{test_run['stderr_sha256']}` | isolation {_isolation_text(test_run.get('isolation'))} | "
        f"python `{versions['python']}` | `{versions['platform']}` | `{versions['git']}`"
    )
    return status_line, evidence_line


def evidence_claim_line(evidence_sha256: str | None, signer_key_id: str | None) -> str:
    if not evidence_sha256:
        return "  - Evidence integrity: `NONE` — no evidence file written (use `--evidence-out`)"
    if signer_key_id:
        return (
            f"  - Evidence integrity: `evidence-sha256:{evidence_sha256}` `SIGNED` (Ed25519 key "
            f"`{signer_key_id}`) — re-check with `--verify-evidence <file> --trusted-pubkey <key>`"
        )
    return (
        f"  - Evidence integrity: `evidence-sha256:{evidence_sha256}` `UNSIGNED` — re-check with "
        "`--verify-evidence <file>`"
    )


def patch_handle_prefix(snap: dict[str, object]) -> str:
    return (
        f"- **Patch Handle:** `{snap['handle']}` (`sha256:{snap['sha256']}` | upstream `{snap['upstream_commit']}` | "
        f"`{snap['changed_files']}` file(s) changed | "
    )


def snapshot_line(snap: dict[str, object]) -> str:
    excluded = snap.get("excluded_bytecode") or []
    return (
        f"- **Snapshot:** `snapshot-sha256:{snap['snapshot_sha256']}` | tree `{snap['tree']}` | "
        f"`{snap['files']}` file(s) | `{len(excluded)}` bytecode file(s) excluded"  # type: ignore[arg-type]
    )


def render_receipt(
    patch_meta: dict[str, object],
    test_run: dict[str, object] | None = None,
    ast_guard_results: list[dict[str, str | int | bool]] | None = None,
    human_reviewed: bool = False,
    evidence_sha256: str | None = None,
    signer_key_id: str | None = None,
) -> str:
    """Formats the Verification Receipt. Test Status comes only from `test_run`."""
    timestamp_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    test_status_line, test_evidence_line = receipt_test_lines(test_run)
    verified = test_run is not None and test_run["status"] == STATUS_PASS

    if ast_guard_results:
        total_tests = sum(int(item["test_count"]) for item in ast_guard_results)
        ast_note = f"PASS (`{len(ast_guard_results)}` test file(s), `{total_tests}` test(s), `0` oracle contamination)"
    else:
        ast_note = "Run with `--test-file <path> --target <Component>` to attach file-level `ASTGuard` verdict"
    review_line = (
        "Diff manually inspected and verified prior to submission"
        if human_reviewed
        else "PENDING — inspect `git diff` manually, then re-run with `--human-reviewed` before pasting into PR"
    )
    execution_claim = (
        f"`{STATUS_NOT_VERIFIED}` — no test command executed"
        if test_run is None
        else f"`{test_run['status']}` — executed by `qf-verify` in a clean export of the snapshot; "
        f"isolation {_isolation_text(test_run.get('isolation'))}"
    )
    lines = [
        "### Verification Receipt (`qf-verify`)",
        f"- **Operator:** `{OPERATOR_HANDLE}` ({OPERATOR_LABEL})",
        patch_handle_prefix(patch_meta) + f"`{timestamp_utc}`)",
        snapshot_line(patch_meta),
        "- **Scope:** tests executed only in a fresh export of the snapshot (never in the repo) + optional `ASTGuard` static check",
        f"- **ASTGuard Check:** {ast_note}",
        test_status_line,
    ]
    if test_evidence_line is not None:
        lines.append(test_evidence_line)
    lines.append(f"- **Human Review:** {review_line}")
    lines.extend(
        [
            "- **Claims:**",
            "  - Source snapshot: `BOUND` — re-check a worktree with `--verify-receipt`, or the archived "
            "snapshot with `--verify-evidence`",
            f"  - Test execution: {execution_claim}",
            evidence_claim_line(evidence_sha256, signer_key_id),
            "  - Independent verification: `NOT_DONE` — only a second party running "
            "`--verify-evidence <file> --rerun --test-cmd <cmd>` on their own machine can establish this",
            "  - Human review: " + ("`SELF_DECLARED` by the operator" if human_reviewed else "`PENDING`"),
        ]
    )
    lines.append(
        "- **AI Assistance Disclosure:** Local/gated synthesis used for draft patch; "
        + ("test command executed and passed (see Test Evidence)" if verified else "NOT verified by a passing test run")
    )
    return "\n".join(lines)


# ── Verification ───────────────────────────────────────────────────────────────


def verify_receipt_binding(receipt_text: str, repo_path: Path, base_ref: str = "HEAD") -> tuple[bool, str]:
    """Re-snapshots `repo_path` and checks the receipt is bound to exactly that snapshot."""
    upstream_match = RECEIPT_UPSTREAM_COMMIT_RE.search(receipt_text)
    if not upstream_match:
        return False, "MISSING_UPSTREAM_COMMIT: Receipt is not bound to an exact upstream commit id."
    handle_match = RECEIPT_HANDLE_RE.search(receipt_text)
    sha_match = RECEIPT_SHA256_RE.search(receipt_text)
    if not handle_match or not sha_match:
        return False, "MALFORMED_RECEIPT: Receipt is missing a valid `qf-verify` handle or `sha256` digest."
    receipt_upstream = upstream_match.group(1).lower()
    receipt_handle = handle_match.group(1).lower()
    receipt_sha = sha_match.group(1).lower()

    live = compute_patch_sha256(repo_path, base_ref=base_ref)
    live_upstream = str(live["upstream_commit"]).lower()
    if receipt_upstream != live_upstream:
        return False, (
            f"UPSTREAM_COMMIT_MISMATCH: Receipt bound to upstream commit {receipt_upstream}, "
            f"but repository {base_ref} is at {live_upstream}."
        )
    if receipt_sha != live["sha256"] or receipt_handle != live["handle"]:
        return False, (
            f"PATCH_DIGEST_MISMATCH: Receipt handle {receipt_handle} does not match the current "
            f"snapshot on upstream commit {live_upstream} ({live['handle']})."
        )
    return True, f"VERIFIED: {live['handle']} bound to exact upstream commit {live_upstream}"


_SNAPSHOT_KEYS = ("upstream_commit", "tree", "snapshot_sha256", "archive_sha256", "object_format", "sha256", "handle")


def verify_evidence(
    evidence_bytes: bytes,
    archive_bytes: bytes | None,
    rerun: bool = False,
    timeout_s: float = DEFAULT_TEST_TIMEOUT_S,
    receipt_text: str | None = None,
    verifier_test_argv: list[str] | None = None,
    signature_bytes: bytes | None = None,
    trusted_raw_pub: bytes | None = None,
    isolation: str = ISOLATION_NONE,
    allow_network: bool = False,
    expose: list[str] | None = None,
    pass_env: list[str] | None = None,
) -> tuple[bool, list[str]]:
    """Re-checks an evidence record without trusting any field it contains: rebuilds the
    snapshot from the archive, recomputes digests, counts and status, and optionally re-runs
    the verifier's own command in a fresh export. ok only if everything passes AND PASS."""
    checks: list[tuple[bool, str]] = []
    notes: list[str] = []

    def check(ok: bool, label: str) -> bool:
        checks.append((ok, label))
        return ok

    def done() -> tuple[bool, list[str]]:
        lines = [f"[{'OK' if ok else 'FAIL'}] {label}" for ok, label in checks]
        return all(ok for ok, _ in checks), lines + notes

    file_sha = hashlib.sha256(evidence_bytes).hexdigest()
    verified_key_id: str | None = None
    if trusted_raw_pub is not None:
        if signature_bytes is None:
            check(False, "evidence signature present (required because a trusted key was pinned)")
        else:
            sig_ok, sig_msg = verify_evidence_signature(evidence_bytes, signature_bytes, trusted_raw_pub)
            if check(sig_ok, sig_msg):
                verified_key_id = key_id_for(trusted_raw_pub)
    else:
        notes.append(
            "[NOTE] signature not checked: no --trusted-pubkey pinned, so this file is only "
            "self-consistent (anyone could have rewritten it)"
        )

    try:
        record = json.loads(evidence_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        check(False, f"evidence file is not valid JSON: {exc}")
        return done()
    if not check(isinstance(record, dict) and record.get("schema") == EVIDENCE_SCHEMA, f"schema is {EVIDENCE_SCHEMA}"):
        return done()
    snap = record.get("snapshot")
    if not check(isinstance(snap, dict) and all(isinstance(snap.get(k), str) for k in _SNAPSHOT_KEYS),
                 "evidence names a snapshot"):
        return done()

    work = Path(tempfile.mkdtemp(prefix="qf-verify-check-"))
    try:
        # Snapshot: archive hash, content digest, tree id and binding — all recomputed.
        if not check(archive_bytes is not None, "snapshot archive present"):
            return done()
        assert archive_bytes is not None
        check(hashlib.sha256(archive_bytes).hexdigest() == snap["archive_sha256"],
              "snapshot archive hash matches the evidence")
        src = work / "src"
        try:
            extract_snapshot_archive(archive_bytes, src)
        except (tarfile.TarError, OSError) as exc:
            check(False, f"snapshot archive extracts safely: {type(exc).__name__}: {exc}")
            return done()
        digest, files = manifest_digest(src)
        check(digest == snap["snapshot_sha256"], f"snapshot content digest recomputes ({files} file(s))")
        try:
            tree = tree_id_of_directory(src, str(snap["object_format"]), work)
        except RuntimeError as exc:
            tree = f"<error: {exc}>"
        check(tree == snap["tree"], f"snapshot git tree id recomputes ({tree[:12]})")
        binding = binding_digest(str(snap["upstream_commit"]), str(snap["tree"]), str(snap["snapshot_sha256"]))
        check(binding == snap["sha256"] and snap["handle"] == f"qf-verify:{binding[:16]}",
              "patch handle binds upstream commit + tree + snapshot digest")

        run = record.get("test_run")
        if not check(isinstance(run, dict), "evidence contains a test run"):
            return done()
        stdout, stderr = run.get("stdout"), run.get("stderr")
        if not check(isinstance(stdout, str) and isinstance(stderr, str), "full stdout/stderr are stored"):
            return done()

        if receipt_text is not None:
            have = receipt_text.splitlines()
            m = RECEIPT_EVIDENCE_RE.search(receipt_text)
            check(bool(m) and m.group(1) == file_sha, f"receipt names this evidence file (evidence-sha256:{file_sha[:16]}…)")
            try:
                handle_prefix = patch_handle_prefix(snap)
                want_snapshot = snapshot_line(snap)
                want_status, want_evidence = receipt_test_lines(run)
            except (KeyError, TypeError, ValueError, AttributeError) as exc:
                check(False, f"evidence is well-formed: {type(exc).__name__}: {exc}")
                return done()
            handle_lines = [ln for ln in have if ln.startswith("- **Patch Handle:** ")]
            check(len(handle_lines) == 1 and handle_lines[0].startswith(handle_prefix),
                  "receipt Patch Handle line matches the evidence")
            check(want_snapshot in have, "receipt Snapshot line matches the evidence")
            claim = next((ln for ln in have if ln.startswith("  - Evidence integrity:")), None)
            allowed = {evidence_claim_line(file_sha, None)}
            if verified_key_id:
                allowed.add(evidence_claim_line(file_sha, verified_key_id))
            check(claim in allowed, "receipt evidence-integrity claim matches what was verified"
                  + ("" if verified_key_id else " (a SIGNED claim needs --trusted-pubkey to be confirmed)"))
            check(want_status in have, "receipt Test Status line matches the evidence")
            check(want_evidence in have, "receipt Test Evidence line matches the evidence")

        check(hashlib.sha256(stdout.encode("utf-8")).hexdigest() == run.get("stdout_sha256"), "stdout hash recomputes")
        check(hashlib.sha256(stderr.encode("utf-8")).hexdigest() == run.get("stderr_sha256"), "stderr hash recomputes")
        counts = parse_test_counts(stdout, stderr)
        check(counts == run.get("counts"), f"test counts re-derived from output: {counts}")
        exit_code = run.get("exit_code")
        launch_error = run.get("launch_error")
        status, reason = classify_test_run(
            exit_code if isinstance(exit_code, int) else None, counts,
            timed_out=bool(run.get("timed_out")),
            launch_error=launch_error if isinstance(launch_error, str) else None,
        )
        check(status == run.get("status"), f"status re-derived from exit code and output: {status} ({reason})")
        check(status == STATUS_PASS, f"re-derived test status is {STATUS_PASS}")

        if rerun:
            command = run.get("command")
            # Never execute a command just because an evidence file names it.
            if check(isinstance(command, list) and bool(command) and command == verifier_test_argv,
                     "verifier's own --test-cmd equals the recorded command"):
                fresh_root = work / "rerun"
                try:
                    extract_snapshot_archive(archive_bytes, fresh_root / "src")
                    fresh = run_test_command(command, fresh_root / "src", fresh_root, timeout_s=timeout_s,
                                             isolation=isolation, allow_network=allow_network,
                                             expose=expose, pass_env=pass_env)
                except (ValueError, tarfile.TarError, OSError) as exc:
                    check(False, f"re-run refused or failed to start: {exc}")
                else:
                    check(fresh["status"] == status and fresh["counts"] == counts,
                          f"re-run in a fresh export on this machine (isolation {isolation}): "
                          f"{fresh['status']} {fresh['counts']} matches the record")
        return done()
    finally:
        _rmtree(work)


# ── Ed25519 evidence signatures ───────────────────────────────────────────────


def load_signing_key(key_path: Path):
    """Loads an unencrypted Ed25519 PEM private key. Refuses keys readable by group/others.
    Never prints or returns key material other than the key object."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519

    if not key_path.is_file():
        raise ValueError(f"signing key not found: {key_path}")
    if key_path.stat().st_mode & 0o077:
        raise ValueError(f"signing key {key_path} is readable by group/others (chmod 600 it)")
    try:
        key = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"signing key could not be loaded: {type(exc).__name__}") from None
    if not isinstance(key, ed25519.Ed25519PrivateKey):
        raise ValueError("signing key is not an Ed25519 private key")
    return key


def _raw_public_key(public_key) -> bytes:
    from cryptography.hazmat.primitives import serialization

    return public_key.public_bytes(encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)


def key_id_for(raw_public_key: bytes) -> str:
    return hashlib.sha256(raw_public_key).hexdigest()[:16]


def sign_evidence(evidence_bytes: bytes, private_key) -> bytes:
    """Detached signature over SIGNATURE_CONTEXT + the exact evidence bytes. The evidence names
    the snapshot archive's SHA-256, so the signature covers the snapshot too."""
    raw_pub = _raw_public_key(private_key.public_key())
    record = {
        "schema": SIGNATURE_SCHEMA,
        "algorithm": "Ed25519",
        "evidence_sha256": hashlib.sha256(evidence_bytes).hexdigest(),
        "key_id": key_id_for(raw_pub),
        "public_key": raw_pub.hex(),  # informational only; verifiers must pin their own copy
        "signature": private_key.sign(SIGNATURE_CONTEXT + evidence_bytes).hex(),
    }
    return (json.dumps(record, indent=2, sort_keys=True) + "\n").encode("utf-8")


def load_trusted_public_key(spec: str) -> bytes:
    """Pinned verifier key: 64 hex chars (raw Ed25519) or a path to a PEM public key."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519

    s = spec.strip().lower()
    if re.fullmatch(r"[0-9a-f]{64}", s):
        return bytes.fromhex(s)
    path = Path(spec)
    if not path.is_file():
        raise ValueError(f"trusted public key is neither 64 hex chars nor a file: {spec!r}")
    try:
        key = serialization.load_pem_public_key(path.read_bytes())
    except ValueError as exc:
        raise ValueError(f"trusted public key could not be loaded: {exc}") from None
    if not isinstance(key, ed25519.Ed25519PublicKey):
        raise ValueError("trusted public key is not Ed25519")
    return _raw_public_key(key)


def verify_evidence_signature(evidence_bytes: bytes, signature_bytes: bytes, trusted_raw_pub: bytes) -> tuple[bool, str]:
    """Checks the detached signature against the verifier's PINNED key only."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric import ed25519

    try:
        sig = json.loads(signature_bytes.decode("utf-8"))
        signature = bytes.fromhex(str(sig["signature"]))
    except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        return False, "signature file is malformed"
    if sig.get("schema") != SIGNATURE_SCHEMA or sig.get("algorithm") != "Ed25519":
        return False, "signature file has an unknown schema or algorithm"
    pinned_id = key_id_for(trusted_raw_pub)
    try:
        ed25519.Ed25519PublicKey.from_public_bytes(trusted_raw_pub).verify(signature, SIGNATURE_CONTEXT + evidence_bytes)
    except InvalidSignature:
        return False, f"Ed25519 signature does NOT verify under pinned key {pinned_id}"
    except ValueError:
        return False, "pinned public key is not a valid Ed25519 key"
    return True, f"Ed25519 signature verifies under pinned key {pinned_id}"


# ── CLI ───────────────────────────────────────────────────────────────────────


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Generate or verify a QuantumFlex Verification Receipt (`qf-verify`).")
    p.add_argument("--template", action="store_true", help="Print the static receipt template (claims nothing) and exit.")
    p.add_argument("--repo", type=Path, default=Path("."), help="Target git worktree to snapshot (never written).")
    p.add_argument("--base", default="HEAD", help="Base ref the snapshot is compared against (default: HEAD).")
    p.add_argument("--expected-commit", default=None, help="Exact commit id `--base` MUST resolve to (fail-closed).")
    p.add_argument("--verify-receipt", type=Path, default=None,
                   help="Verify a receipt: alone, against a fresh snapshot of --repo; with --verify-evidence, against that evidence.")
    p.add_argument("--verify-evidence", type=Path, default=None,
                   help="Re-check an evidence JSON: rebuild the snapshot from its archive, recompute digests, counts and status.")
    p.add_argument("--snapshot", type=Path, default=None,
                   help="With --verify-evidence: snapshot archive (default: <evidence>.snapshot.tar).")
    p.add_argument("--rerun", action="store_true",
                   help="With --verify-evidence: re-run in a fresh export. Requires --test-cmd equal to the recorded command.")
    p.add_argument("--test-file", action="append", type=Path, default=[], help="Test file to check with ASTGuard (repeatable).")
    p.add_argument("--target", default="TargetComponent", help="Target component name for ASTGuard redeclaration checks.")
    p.add_argument("--test-cmd", default=None,
                   help="Test command to EXECUTE in a clean export of the snapshot (no shell; split with shlex).")
    p.add_argument("--test-timeout", type=float, default=DEFAULT_TEST_TIMEOUT_S,
                   help=f"Seconds before the test run is killed and marked INCOMPLETE (default {DEFAULT_TEST_TIMEOUT_S:.0f}).")
    p.add_argument("--isolation", choices=("auto", ISOLATION_BWRAP, ISOLATION_NONE), default="auto",
                   help="auto: bubblewrap sandbox when available, else none (stated in the receipt).")
    p.add_argument("--allow-network", action="store_true", help="Give the sandboxed tests network access (recorded).")
    p.add_argument("--expose", action="append", default=[],
                   help="Extra read-only path the sandbox may see, e.g. a toolchain under /home (repeatable, recorded).")
    p.add_argument("--pass-env", action="append", default=[],
                   help="Pass this environment variable into the tests (repeatable; value recorded as SHA-256). "
                        "Test-selection, code-injection and secret-looking names are refused.")
    p.add_argument("--evidence-out", type=Path, default=None,
                   help="Write the evidence JSON here, plus <file>.snapshot.tar (and <file>.sig when signing).")
    p.add_argument("--sign-key", type=Path, default=None,
                   help="Ed25519 PEM private key (chmod 600) to sign the evidence. Requires --evidence-out. No default.")
    p.add_argument("--trusted-pubkey", default=None,
                   help="With --verify-evidence: pinned Ed25519 public key (64 hex or PEM path). Makes a valid signature mandatory.")
    p.add_argument("--signature", type=Path, default=None, help="With --verify-evidence: signature file (default <evidence>.sig).")
    p.add_argument("--pytest-summary", default=None, help=argparse.SUPPRESS)  # removed: self-reported summaries are rejected
    p.add_argument("--human-reviewed", action="store_true", help="Operator declares they inspected the diff (shown as SELF_DECLARED).")
    p.add_argument("--allow-empty", action="store_true", help="Allow a receipt when the snapshot equals the base commit.")
    return p


def _stdout_file_in_repo(top: Path) -> str | None:
    """If stdout is redirected into a file inside the repo, return its path: that file would be
    captured (empty) in the snapshot and the receipt could never verify."""
    try:
        out_stat = os.fstat(sys.stdout.fileno())
    except (AttributeError, OSError, ValueError):
        return None
    if not stat.S_ISREG(out_stat.st_mode):
        return None
    try:
        listed = _git(["ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=top)
    except RuntimeError:
        return None
    for rel in listed.decode("utf-8", "surrogateescape").split("\0"):
        if not rel:
            continue
        try:
            if os.path.samestat(out_stat, os.stat(top / rel)):
                return rel
        except OSError:
            continue
    return None


def _fail(msg: str, code: int) -> int:
    print(f"[FAIL-CLOSED] {msg}", file=sys.stderr)
    return code


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    generating = not (args.template or args.verify_evidence is not None or args.verify_receipt is not None)
    rerunning = args.verify_evidence is not None and args.rerun

    # Flags that would otherwise be silently ignored are errors.
    if not generating:
        misplaced = [f for f, v in (
            ("--sign-key", args.sign_key), ("--evidence-out", args.evidence_out), ("--test-file", args.test_file),
            ("--human-reviewed", args.human_reviewed), ("--expected-commit", args.expected_commit),
            ("--allow-empty", args.allow_empty),
        ) if v]
        if misplaced:
            return _fail(f"{', '.join(misplaced)} can be used only when generating a receipt "
                         "(not with --template, --verify-receipt or --verify-evidence)", 2)
    if args.verify_evidence is None:
        misplaced = [f for f, v in (("--rerun", args.rerun), ("--trusted-pubkey", args.trusted_pubkey),
                                    ("--signature", args.signature), ("--snapshot", args.snapshot)) if v]
        if args.verify_receipt is not None and args.test_cmd is not None:
            misplaced.append("--test-cmd (with --verify-receipt)")
        if misplaced:
            return _fail(f"{', '.join(misplaced)} can be used only with --verify-evidence "
                         "(it would otherwise be silently ignored)", 2)
    if not (generating or rerunning):
        misplaced = [f for f, v in (
            ("--expose", args.expose), ("--pass-env", args.pass_env), ("--allow-network", args.allow_network),
            ("--isolation", args.isolation != "auto"),
            ("--test-cmd", args.test_cmd if (args.template or args.verify_evidence is not None) else None),
        ) if v]
        if misplaced:
            return _fail(f"{', '.join(misplaced)} only apply when tests run (generation, or --verify-evidence --rerun)", 2)

    if args.template:
        print(STATIC_RECEIPT_TEMPLATE)
        return 0
    if args.pytest_summary is not None:
        return _fail("--pytest-summary is no longer accepted: a self-reported summary is not evidence. "
                     "Use --test-cmd so qf-verify runs the tests itself.", 2)

    # Validate the test command and passed-through names before doing any work.
    test_argv: list[str] | None = None
    if args.test_cmd is not None:
        try:
            test_argv = shlex.split(args.test_cmd)
            if not test_argv:
                raise ValueError("empty test command")
            _refuse_publishing_commands(test_argv)
            controlled_env(Path("/nonexistent"), args.pass_env)
        except ValueError as exc:
            return _fail(f"invalid --test-cmd/--pass-env: {exc}", 2)

    isolation = ISOLATION_NONE
    bwrap_ver: str | None = None
    if (generating and test_argv is not None) or rerunning:
        try:
            isolation, bwrap_ver = resolve_isolation(args.isolation)
        except ValueError as exc:
            return _fail(str(exc), 2)
        if isolation == ISOLATION_NONE:
            print("[!] no OS sandbox: tests run with a controlled environment only (receipt says isolation NONE)",
                  file=sys.stderr)

    if args.verify_evidence is not None:
        evidence_path = args.verify_evidence.resolve()
        if not evidence_path.is_file():
            print(f"[!] Evidence file not found: {evidence_path}", file=sys.stderr)
            return 2
        receipt_text = None
        if args.verify_receipt is not None:
            if not args.verify_receipt.is_file():
                print(f"[!] Receipt file not found: {args.verify_receipt}", file=sys.stderr)
                return 2
            receipt_text = args.verify_receipt.read_text(encoding="utf-8")
        archive_path = args.snapshot or evidence_path.with_name(evidence_path.name + ".snapshot.tar")
        sig_path = args.signature or evidence_path.with_name(evidence_path.name + ".sig")
        trusted_raw_pub = None
        if args.trusted_pubkey is not None:
            try:
                trusted_raw_pub = load_trusted_public_key(args.trusted_pubkey)
            except ValueError as exc:
                return _fail(str(exc), 2)
        ok, lines = verify_evidence(
            evidence_path.read_bytes(),
            archive_path.read_bytes() if archive_path.is_file() else None,
            rerun=args.rerun,
            timeout_s=args.test_timeout,
            receipt_text=receipt_text,
            verifier_test_argv=test_argv,
            signature_bytes=sig_path.read_bytes() if sig_path.is_file() else None,
            trusted_raw_pub=trusted_raw_pub,
            isolation=isolation,
            allow_network=args.allow_network,
            expose=args.expose,
            pass_env=args.pass_env,
        )
        print("\n".join(lines))
        if not ok:
            print("[FAIL-CLOSED] evidence did not verify", file=sys.stderr)
            return 1
        print("EVIDENCE VERIFIED" + (" (re-run matched on this machine)" if args.rerun else " (not re-run)"))
        return 0

    repo_path = args.repo.resolve()
    if not repo_path.exists():
        print(f"[!] Target repo path does not exist: {repo_path}", file=sys.stderr)
        return 2

    if args.verify_receipt is not None:
        receipt_path = args.verify_receipt.resolve()
        if not receipt_path.is_file():
            print(f"[!] Receipt file not found: {receipt_path}", file=sys.stderr)
            return 2
        try:
            ok, msg = verify_receipt_binding(receipt_path.read_text(encoding="utf-8"), repo_path, base_ref=args.base)
        except RuntimeError as exc:
            print(f"[!] {exc}", file=sys.stderr)
            return 2
        if not ok:
            return _fail(msg, 1)
        print(msg)
        return 0

    # ── Generate ──
    try:
        top = Path(_git_text(["rev-parse", "--show-toplevel"], cwd=repo_path))
    except RuntimeError as exc:
        print(f"[!] {exc}", file=sys.stderr)
        return 2
    if args.evidence_out is not None:
        out_abs = args.evidence_out.resolve()
        if out_abs == top or top in out_abs.parents:
            return _fail(f"--evidence-out {out_abs} is inside the target repo; the next snapshot would capture it. "
                         "Write evidence outside the repo.", 2)
    redirected = _stdout_file_in_repo(top)
    if redirected is not None:
        return _fail(f"stdout is a file inside the target repo ({redirected}); the snapshot would capture it and "
                     "the receipt could never verify. Redirect the receipt outside the repo.", 2)
    signing_key = None
    if args.sign_key is not None:
        if args.evidence_out is None:
            return _fail("--sign-key requires --evidence-out", 2)
        try:
            signing_key = load_signing_key(args.sign_key)
        except ValueError as exc:
            return _fail(str(exc), 2)

    work = Path(tempfile.mkdtemp(prefix="qf-verify-"))
    try:
        try:
            snap = build_snapshot(repo_path, args.base, work / "snap")
        except RuntimeError as exc:
            print(f"[!] {exc}", file=sys.stderr)
            return 2

        if args.expected_commit is not None:
            expected = args.expected_commit.strip().lower()
            if not FULL_COMMIT_SHA_RE.match(expected) or expected != snap["upstream_commit"]:
                return _fail(f"UPSTREAM_COMMIT_MISMATCH: Expected exact upstream commit {expected!r}, but "
                             f"repository {args.base} resolved to {snap['upstream_commit']}.", 1)
        if snap["tree"] == snap["base_tree"] and not args.allow_empty:
            print("[!] The snapshot is identical to the base commit (no changes). Edit the patch in your "
                  "worktree or pass `--template` for the static receipt.", file=sys.stderr)
            return 1

        ast_results: list[dict[str, str | int | bool]] | None = None
        if args.test_file:
            resolved_files: list[Path] = []
            for tf in args.test_file:
                candidate = tf if tf.is_absolute() else (repo_path / tf)
                if not candidate.is_file():
                    print(f"[!] Test file not found: {candidate}", file=sys.stderr)
                    return 2
                resolved_files.append(candidate)
            ast_results = verify_test_files_with_ast_guard(resolved_files, target_component=args.target)
            failures = [r for r in ast_results if not r["valid"]]
            if failures:
                for fail in failures:
                    print(f"[FAIL-CLOSED] ASTGuard rejected {fail['file']}: {fail['violation']} — {fail['reason']}",
                          file=sys.stderr)
                return 1

        export = Path(str(snap.pop("export")))
        archive = write_snapshot_archive(export)  # before the run: the pristine snapshot
        snap["archive_sha256"] = hashlib.sha256(archive).hexdigest()

        test_run: dict[str, object] | None = None
        if test_argv is not None:
            try:
                test_run = run_test_command(test_argv, export, work / "snap", timeout_s=args.test_timeout,
                                            isolation=isolation, allow_network=args.allow_network,
                                            expose=args.expose, pass_env=args.pass_env)
            except ValueError as exc:
                return _fail(f"invalid --test-cmd: {exc}", 2)
            versions = test_run.get("tool_versions")
            if bwrap_ver and isinstance(versions, dict):
                versions["bwrap"] = bwrap_ver

        evidence_sha256: str | None = None
        signer_key_id: str | None = None
        if args.evidence_out is not None:
            record = {
                "schema": EVIDENCE_SCHEMA,
                "base_ref": args.base,
                "snapshot": snap,
                "test_run": test_run,
                "ast_guard": ast_results,
                "human_reviewed": bool(args.human_reviewed),
            }
            evidence_bytes = (json.dumps(record, indent=2, sort_keys=True) + "\n").encode("utf-8")
            evidence_sha256 = hashlib.sha256(evidence_bytes).hexdigest()
            signature_bytes = sign_evidence(evidence_bytes, signing_key) if signing_key is not None else None
            if signature_bytes is not None:
                signer_key_id = json.loads(signature_bytes)["key_id"]
            # Evidence first: a receipt is printed only once everything it names exists.
            try:
                args.evidence_out.with_name(args.evidence_out.name + ".snapshot.tar").write_bytes(archive)
                args.evidence_out.write_bytes(evidence_bytes)
                if signature_bytes is not None:
                    args.evidence_out.with_name(args.evidence_out.name + ".sig").write_bytes(signature_bytes)
            except OSError as exc:
                return _fail(f"could not write evidence: {exc}. No receipt issued.", 2)

        print(render_receipt(
            patch_meta=snap, test_run=test_run, ast_guard_results=ast_results,
            human_reviewed=args.human_reviewed, evidence_sha256=evidence_sha256, signer_key_id=signer_key_id,
        ))
        if test_run is not None and test_run["status"] != STATUS_PASS:
            return _fail(f"test run status {test_run['status']}: {test_run['reason']}", 1)
        return 0
    finally:
        _rmtree(work)


if __name__ == "__main__":
    raise SystemExit(main())
