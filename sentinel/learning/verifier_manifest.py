"""
QuantumFlex Milestone 7: Signed Verifier Manifest (P1.1)
Governing Invariant: The system can become more intelligent without becoming more authoritative.

Enforces execution integrity of the verification operator f:
  M_f = Sign_{K_release}( SHA256( H_source || H_lockfile || H_runtime || H_config || H_env || H_testsuite ) )

If any component hash diverges from the signed composite manifest, verification
fails closed and claim ratification is strictly prohibited.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field, asdict
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from typing import Any, Dict, List, Optional, Tuple, Union

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.hazmat.primitives import serialization


DEFAULT_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MANIFEST_PATH = DEFAULT_REPO_ROOT / "release" / "VERIFIER_MANIFEST.json"
DEFAULT_PUBLIC_KEY_PATH = DEFAULT_REPO_ROOT / "release" / "release_signing_key.pub"

OPERATOR_SOURCE_FILES: List[str] = [
    "sentinel/learning/truth_equation.py",
    "sentinel/learning/epistemic_ledger.py",
    "sentinel/learning/experiment_engine.py",
    "sentinel/learning/ledger_checkpoint.py",
    "sentinel/learning/verifier_manifest.py",
    "sentinel/hardware/tpm_anchor.py",
]

CONFIG_FILES: List[str] = [
    "sentinel/learning/schema.sql",
]

TESTSUITE_FILES: List[str] = [
    "tests/test_milestone7_governance_gates.py",
    "tests/test_hardware_anchor.py",
]


@dataclass(frozen=True)
class VerifierManifest:
    operator_id: str
    manifest_version: str
    h_source: str
    h_lockfile: str
    h_runtime: str
    h_config: str
    h_env: str
    h_testsuite: str
    composite_digest: str
    created_at: float = field(default_factory=time.time)
    signature_b64: Optional[str] = None
    key_id: str = "release-a5-ed25519-v1"
    public_key_pin: str = "release/release_signing_key.pub"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, sort_keys=True)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> VerifierManifest:
        return cls(**data)

    @classmethod
    def from_json(cls, text: str) -> VerifierManifest:
        return cls.from_dict(json.loads(text))


def compute_file_sha256(path: Path) -> str:
    if not path.is_file():
        raise FileNotFoundError(f"Target file for manifest not found: {path}")
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def compute_source_hash(repo_root: Path, file_list: Optional[List[str]] = None) -> str:
    """
    Computes canonical tree hash over operator source files H_source.
    """
    files = sorted(file_list or OPERATOR_SOURCE_FILES)
    lines: List[str] = []
    for rel_path in files:
        full_path = repo_root / rel_path
        file_hash = compute_file_sha256(full_path)
        lines.append(f"{rel_path}:{file_hash}")
    tree_repr = "\n".join(lines).encode("utf-8")
    return hashlib.sha256(tree_repr).hexdigest()


def compute_lockfile_hash(repo_root: Path) -> str:
    """
    Computes H_lockfile for dependencies.
    """
    candidates = ["requirements.txt", "uv.lock", "pyproject.toml"]
    for c in candidates:
        p = repo_root / c
        if p.is_file():
            return compute_file_sha256(p)
    return hashlib.sha256(b"NO_LOCKFILE_PRESENT").hexdigest()


def compute_runtime_hash() -> str:
    """
    Computes H_runtime from Python version, implementation, and platform.
    """
    runtime_str = f"{sys.implementation.name}:{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}:{sys.platform}"
    return hashlib.sha256(runtime_str.encode("utf-8")).hexdigest()


def compute_config_hash(repo_root: Path, config_files: Optional[List[str]] = None) -> str:
    """
    Computes H_config from invariant and database schema files.
    """
    files = sorted(config_files or CONFIG_FILES)
    lines: List[str] = []
    for rel_path in files:
        full_path = repo_root / rel_path
        lines.append(f"{rel_path}:{compute_file_sha256(full_path)}")
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def compute_env_hash() -> str:
    """
    Computes H_env from Python runtime environment flags and byteorder.
    """
    env_str = f"byteorder={sys.byteorder}:flags={sys.flags}:dont_write_bytecode={sys.dont_write_bytecode}"
    return hashlib.sha256(env_str.encode("utf-8")).hexdigest()


def compute_testsuite_hash(repo_root: Path, test_files: Optional[List[str]] = None) -> str:
    """
    Computes H_testsuite over governance test specifications.
    """
    files = sorted(test_files or TESTSUITE_FILES)
    lines: List[str] = []
    for rel_path in files:
        full_path = repo_root / rel_path
        lines.append(f"{rel_path}:{compute_file_sha256(full_path)}")
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def compute_composite_manifest_digest(
    h_source: str,
    h_lockfile: str,
    h_runtime: str,
    h_config: str,
    h_env: str,
    h_testsuite: str
) -> str:
    """
    Computes composite digest: SHA256(H_source || H_lockfile || H_runtime || H_config || H_env || H_testsuite)
    """
    composite_str = f"{h_source}:{h_lockfile}:{h_runtime}:{h_config}:{h_env}:{h_testsuite}"
    return hashlib.sha256(composite_str.encode("utf-8")).hexdigest()


def build_verifier_manifest(
    repo_root: Optional[Path] = None,
    operator_id: str = "quantumflex-truth-evaluator-v1",
    manifest_version: str = "1.0.0"
) -> VerifierManifest:
    """
    Gathers live hashes across all six dimensions and creates an unsigned VerifierManifest.
    """
    root = repo_root or DEFAULT_REPO_ROOT
    h_src = compute_source_hash(root)
    h_lock = compute_lockfile_hash(root)
    h_rt = compute_runtime_hash()
    h_cfg = compute_config_hash(root)
    h_env = compute_env_hash()
    h_ts = compute_testsuite_hash(root)

    composite = compute_composite_manifest_digest(
        h_source=h_src,
        h_lockfile=h_lock,
        h_runtime=h_rt,
        h_config=h_cfg,
        h_env=h_env,
        h_testsuite=h_ts
    )

    return VerifierManifest(
        operator_id=operator_id,
        manifest_version=manifest_version,
        h_source=h_src,
        h_lockfile=h_lock,
        h_runtime=h_rt,
        h_config=h_cfg,
        h_env=h_env,
        h_testsuite=h_ts,
        composite_digest=composite,
        created_at=time.time(),
        key_id="release-a5-ed25519-v1",
        public_key_pin="release/release_signing_key.pub"
    )


def sign_verifier_manifest(
    manifest: VerifierManifest,
    signing_key: ed25519.Ed25519PrivateKey
) -> VerifierManifest:
    """
    Signs the composite digest with an Ed25519 release private key.
    """
    raw_sig = signing_key.sign(manifest.composite_digest.encode("utf-8"))
    sig_b64 = base64.b64encode(raw_sig).decode("ascii")

    # Return new frozen instance with signature attached
    d = manifest.to_dict()
    d["signature_b64"] = sig_b64
    return VerifierManifest.from_dict(d)


def verify_manifest_signature(
    manifest: VerifierManifest,
    public_key: Union[ed25519.Ed25519PublicKey, Path, str]
) -> Tuple[bool, str]:
    """
    Verifies that the manifest's Ed25519 digital signature is authentic.
    """
    if not manifest.signature_b64:
        return False, "SIGNATURE_MISSING"

    pub: ed25519.Ed25519PublicKey
    if isinstance(public_key, (str, Path)):
        p = Path(public_key)
        if not p.is_file():
            return False, f"PUBLIC_KEY_FILE_NOT_FOUND: {p}"
        with open(p, "rb") as f:
            pub = serialization.load_pem_public_key(f.read())
    elif isinstance(public_key, ed25519.Ed25519PublicKey):
        pub = public_key
    else:
        return False, f"INVALID_KEY_TYPE: {type(public_key)}"

    try:
        sig_bytes = base64.b64decode(manifest.signature_b64)
        pub.verify(sig_bytes, manifest.composite_digest.encode("utf-8"))
        return True, "SIGNATURE_VALID"
    except (InvalidSignature, ValueError) as err:
        return False, f"SIGNATURE_INVALID: {err}"


def verify_runtime_operator(
    manifest: VerifierManifest,
    repo_root: Optional[Path] = None,
    public_key: Optional[Union[ed25519.Ed25519PublicKey, Path, str]] = None
) -> Tuple[bool, str, Dict[str, bool]]:
    """
    Full composite verification:
    1. Validates Ed25519 signature over composite_digest.
    2. Re-computes live hashes across all 6 axes and verifies exact match.
    Returns (is_valid, reason, dimension_results).
    """
    root = repo_root or DEFAULT_REPO_ROOT
    pk = public_key or DEFAULT_PUBLIC_KEY_PATH

    # 1. Signature check
    sig_ok, sig_msg = verify_manifest_signature(manifest, pk)
    if not sig_ok:
        return False, sig_msg, {"signature": False}

    # 2. Check each dimension
    cur_src = compute_source_hash(root)
    cur_lock = compute_lockfile_hash(root)
    cur_rt = compute_runtime_hash()
    cur_cfg = compute_config_hash(root)
    cur_env = compute_env_hash()
    cur_ts = compute_testsuite_hash(root)

    dimensions = {
        "source": cur_src == manifest.h_source,
        "lockfile": cur_lock == manifest.h_lockfile,
        "runtime": cur_rt == manifest.h_runtime,
        "config": cur_cfg == manifest.h_config,
        "env": cur_env == manifest.h_env,
        "testsuite": cur_ts == manifest.h_testsuite,
    }

    failed_dims = [dim for dim, ok in dimensions.items() if not ok]
    if failed_dims:
        return False, f"EXECUTION_INTEGRITY_COMPROMISED: Failed dimensions: {', '.join(failed_dims)}", dimensions

    # 3. Check composite digest recalculation
    cur_composite = compute_composite_manifest_digest(
        h_source=cur_src,
        h_lockfile=cur_lock,
        h_runtime=cur_rt,
        h_config=cur_cfg,
        h_env=cur_env,
        h_testsuite=cur_ts
    )
    if cur_composite != manifest.composite_digest:
        return False, "COMPOSITE_DIGEST_MISMATCH", dimensions

    return True, "VERIFIER_MANIFEST_VERIFIED", dimensions


def verify_runtime_operator_manifest(
    manifest_path: Optional[Path] = None,
    public_key_path: Optional[Path] = None,
    repo_root: Optional[Path] = None
) -> Tuple[bool, str]:
    """
    Convenience loader and validator for the active runtime.
    """
    path = manifest_path or Path(os.environ.get("QF_VERIFIER_MANIFEST_PATH", str(DEFAULT_MANIFEST_PATH)))
    if not path.is_file():
        # In strict fail-closed mode, missing manifest fails
        return False, f"VERIFIER_MANIFEST_MISSING: {path}"

    try:
        with open(path, "r", encoding="utf-8") as f:
            manifest = VerifierManifest.from_json(f.read())
    except Exception as err:
        return False, f"VERIFIER_MANIFEST_PARSE_ERROR: {err}"

    pk = public_key_path or DEFAULT_PUBLIC_KEY_PATH
    is_valid, msg, _ = verify_runtime_operator(manifest, repo_root=repo_root, public_key=pk)
    return is_valid, msg

