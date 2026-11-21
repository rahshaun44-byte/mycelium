"""
QFSV-02: Execution Isolation Verification
=========================================
Exercises live disposable rootless Podman containers via
`mcp_layer/security/launch_agent_sandbox.sh` and `seccomp-agent-worker.json`
to prove runtime enforcement of filesystem, capability, network, and seccomp boundaries.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path("/home/quant/mycelium")
SANDBOX_SH = REPO_ROOT / "mcp_layer" / "security" / "launch_agent_sandbox.sh"
TEST_IMAGE = "docker.io/library/python:3.12-slim"


def _podman_ready() -> bool:
    if not shutil.which("podman") or not SANDBOX_SH.exists():
        return False
    res = subprocess.run(
        ["podman", "image", "exists", TEST_IMAGE],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return res.returncode == 0


pytestmark = pytest.mark.skipif(
    not _podman_ready(),
    reason=f"Rootless podman or cached image {TEST_IMAGE} unavailable",
)


def _run_in_sandbox(
    py_code: str,
    *,
    ro_dir: Path | None = None,
    rw_dir: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["QF_AGENT_IMAGE"] = TEST_IMAGE
    if ro_dir is not None:
        env["QF_AGENT_WORKSPACE_RO"] = str(ro_dir)
    else:
        env.pop("QF_AGENT_WORKSPACE_RO", None)
    if rw_dir is not None:
        env["QF_AGENT_WORKSPACE_RW"] = str(rw_dir)
    else:
        env.pop("QF_AGENT_WORKSPACE_RW", None)

    return subprocess.run(
        [str(SANDBOX_SH), "python3", "-c", py_code],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_qfsv02_1_rootless_caps_nonewprivs_and_seccomp_active() -> None:
    """Verify rootless host mapping, CapEff=0, NoNewPrivs=1, and Seccomp=2 inside live container."""
    rootless = subprocess.check_output(
        ["podman", "info", "--format", "{{.Host.Security.Rootless}}"],
        text=True,
    ).strip()
    assert rootless == "true"

    code = """
from pathlib import Path
status = dict(
    line.split(":", 1)
    for line in Path("/proc/self/status").read_text().splitlines()
    if ":" in line
)
uid_map = Path("/proc/self/uid_map").read_text().strip().split()
print("CapEff=" + status["CapEff"].strip())
print("NoNewPrivs=" + status["NoNewPrivs"].strip())
print("Seccomp=" + status["Seccomp"].strip())
print("HostUID=" + uid_map[1])
"""
    res = _run_in_sandbox(code)
    assert res.returncode == 0, res.stderr
    lines = dict(line.split("=", 1) for line in res.stdout.strip().splitlines())
    assert lines["CapEff"] == "0000000000000000"
    assert lines["NoNewPrivs"] == "1"
    assert lines["Seccomp"] == "2"  # SECCOMP_MODE_FILTER
    assert int(lines["HostUID"]) >= 1000


def test_qfsv02_2_readonly_rootfs_and_noexec_tmp() -> None:
    """Verify --read-only blocks rootfs writes and --tmpfs noexec blocks executing /tmp scripts."""
    code = """
import errno, os, subprocess
try:
    open("/etc/qf_escape_test", "w").write("x")
    raise AssertionError("Expected EROFS on /etc")
except OSError as e:
    assert e.errno == errno.EROFS, f"unexpected errno: {e}"

p = "/tmp/test_exec.sh"
with open(p, "w") as f:
    f.write("#!/bin/sh\\necho pwned\\n")
os.chmod(p, 0o755)
try:
    subprocess.run([p], check=True)
    raise AssertionError("Expected PermissionError on noexec /tmp")
except PermissionError:
    pass
print("READONLY_AND_NOEXEC_OK")
"""
    res = _run_in_sandbox(code)
    assert res.returncode == 0, res.stderr
    assert "READONLY_AND_NOEXEC_OK" in res.stdout


def test_qfsv02_3_filesystem_mount_boundaries(tmp_path: Path) -> None:
    """Verify :ro mount cannot be mutated, :rw scratch works, and host repo is unreachable."""
    ro_dir = tmp_path / "ro"
    rw_dir = tmp_path / "rw"
    ro_dir.mkdir()
    rw_dir.mkdir()
    (ro_dir / "allowed.txt").write_text("hello-ro", encoding="utf-8")

    code = """
import errno
from pathlib import Path

assert Path("/workspace/allowed.txt").read_text() == "hello-ro"
try:
    Path("/workspace/evil.txt").write_text("x")
    raise AssertionError("Expected EROFS on :ro mount")
except OSError as e:
    assert e.errno == errno.EROFS, f"unexpected errno: {e}"

Path("/scratch/out.txt").write_text("ok-rw")
assert not Path("/home/quant/mycelium").exists()
print("FS_BOUNDARIES_OK")
"""
    res = _run_in_sandbox(code, ro_dir=ro_dir, rw_dir=rw_dir)
    assert res.returncode == 0, res.stderr
    assert "FS_BOUNDARIES_OK" in res.stdout
    assert (rw_dir / "out.txt").read_text(encoding="utf-8") == "ok-rw"


def test_qfsv02_4_network_isolation_enforced() -> None:
    """Verify --network=none blocks outbound WAN and host-localhost service connections."""
    code = """
import socket
for host, port in [("1.1.1.1", 80), ("127.0.0.1", 8181), ("127.0.0.1", 11434)]:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(1.0)
    try:
        s.connect((host, port))
        raise AssertionError(f"Unexpected connection to {host}:{port}")
    except OSError:
        pass
    finally:
        s.close()
print("NETWORK_ISOLATED_OK")
"""
    res = _run_in_sandbox(code)
    assert res.returncode == 0, res.stderr
    assert "NETWORK_ISOLATED_OK" in res.stdout


def test_qfsv02_5_seccomp_blocks_prohibited_syscalls_with_eperm() -> None:
    """Verify loaded seccomp filter denies ptrace (101), unshare (272), and bpf (321) with EPERM."""
    code = """
import ctypes, errno, platform
assert platform.machine() == "x86_64", f"unexpected arch: {platform.machine()}"
libc = ctypes.CDLL("libc.so.6", use_errno=True)
# x86_64 syscall numbers: ptrace=101, unshare=272, bpf=321
for name, nr in [("ptrace", 101), ("unshare", 272), ("bpf", 321)]:
    ctypes.set_errno(0)
    rc = libc.syscall(nr, 0, 0, 0, 0)
    err = ctypes.get_errno()
    assert rc == -1, f"{name} unexpectedly succeeded: rc={rc}"
    assert err == errno.EPERM, f"{name} expected EPERM ({errno.EPERM}), got {err}"
print("SECCOMP_EPERM_OK")
"""
    res = _run_in_sandbox(code)
    assert res.returncode == 0, res.stderr
    assert "SECCOMP_EPERM_OK" in res.stdout
