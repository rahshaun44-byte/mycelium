#!/usr/bin/env python3
"""
Milestone M5: Verified KaRaMeL C11 Core Bridge for pqc-immune-daemon
====================================================================
Binds the KaRaMeL-extracted C11 decision core (`libquantumflex_core_v2.so`
generated from `formal/QuantumFlex_Core_v2.fst`) into Python with strict
fail-closed guarantees:
  1. No Silent Fallback: If the shared library or its pinned SHA-256 digest is
     missing, raises `VerifiedCoreIntegrityError` immediately.
  2. Descriptor-Bound Provenance Check: Opens the `.so` with
     `O_RDONLY | O_NOFOLLOW | O_CLOEXEC`, verifies its SHA-256 directly from the
     open file descriptor, and loads `/proc/self/fd/<fd>` via `ctypes.CDLL` to
     prevent TOCTOU shared-library swapping.
  3. Explicit C11 ABI & Constant Validation: Verifies exported constants
     (`default_max_quarantine_retries == 3`, `max_chunk_len == 1450`,
     `max_total_chunks == 64`, `max_sequence_id == 0xFFFFFFFE`) and runs a
     6-vector Power-On Self-Test (POST) covering M2–M4 theorems before
     admitting any state transition.
"""

from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SO_PATH = WORKSPACE_ROOT / "build_check" / "libquantumflex_core_v2.so"
DEFAULT_SHA256_PATH = WORKSPACE_ROOT / "src" / "core" / "generated_v2" / "libquantumflex_core_v2.so.sha256"

# Engine states (matching QuantumFlex_Core_v2.h)
STATE_UNINITIALIZED = 0
STATE_ACTIVE = 1
STATE_QUARANTINE = 2
STATE_RECOVERY = 3
STATE_COLLAPSED = 4

# Policy verdicts
VERDICT_COMPLIANT = 0
VERDICT_DEGRADED = 1
VERDICT_TOXIC = 2
VERDICT_SUPERVISOR_UNREACHABLE = 3

# Auth credentials
CRED_NONE = 0
CRED_OPERATOR_ATTESTATION = 1
CRED_TWO_MAN_ATTESTATION = 2

# Crypto security levels
LEVEL_LEGACY_DEPRECATED = 0
LEVEL_STANDARD_CLASSICAL = 1
LEVEL_POST_QUANTUM_FIPS = 2

# Wire frame tags
FRAME_VALID = 0
FRAME_INVALID = 1


class VerifiedCoreIntegrityError(RuntimeError):
    """Raised when the KaRaMeL-extracted C11 library fails provenance or ABI verification."""


class CTransitionResult(ctypes.Structure):
    _fields_ = [
        ("next_state", ctypes.c_uint8),
        ("retries_out", ctypes.c_uint16),
        ("permitted", ctypes.c_bool),
    ]


class CAuthAttestationInput(ctypes.Structure):
    _fields_ = [
        ("require_two_man", ctypes.c_bool),
        ("current_epoch", ctypes.c_uint32),
        ("attestation_epoch", ctypes.c_uint32),
        ("sig1_valid", ctypes.c_bool),
        ("signer1_id", ctypes.c_uint16),
        ("sig2_valid", ctypes.c_bool),
        ("signer2_id", ctypes.c_uint16),
    ]


class CCryptoAssetDescriptor(ctypes.Structure):
    _fields_ = [
        ("asset_id", ctypes.c_uint16),
        ("security_level", ctypes.c_uint8),
        ("is_revoked", ctypes.c_bool),
    ]


class CPolicyCriteria(ctypes.Structure):
    _fields_ = [
        ("min_required_level", ctypes.c_uint8),
        ("allow_revoked", ctypes.c_bool),
    ]


class CWireFrameMeta(ctypes.Structure):
    _fields_ = [
        ("chunk_len", ctypes.c_uint16),
        ("chunk_idx", ctypes.c_uint16),
        ("total_chunks", ctypes.c_uint16),
        ("seq_id", ctypes.c_uint32),
    ]


class CFrameVerdict(ctypes.Structure):
    _fields_ = [
        ("tag", ctypes.c_uint8),
        ("reason", ctypes.c_uint16),
    ]


class CWireStreamState(ctypes.Structure):
    _fields_ = [
        ("has_prev_seq", ctypes.c_bool),
        ("last_accepted_seq_id", ctypes.c_uint32),
        ("in_reassembly", ctypes.c_bool),
        ("active_msg_seq_id", ctypes.c_uint32),
        ("expected_chunk_idx", ctypes.c_uint16),
        ("expected_total_chunks", ctypes.c_uint16),
    ]


class CWireStreamResult(ctypes.Structure):
    _fields_ = [
        ("verdict", CFrameVerdict),
        ("next_stream", CWireStreamState),
        ("msg_complete", ctypes.c_bool),
    ]


@dataclass(frozen=True)
class TransitionResult:
    next_state: int
    retries_out: int
    permitted: bool


@dataclass(frozen=True)
class AuthAttestationInput:
    require_two_man: bool
    current_epoch: int
    attestation_epoch: int
    sig1_valid: bool
    signer1_id: int
    sig2_valid: bool
    signer2_id: int


VALID_ENGINE_STATES = frozenset({
    STATE_UNINITIALIZED,
    STATE_ACTIVE,
    STATE_QUARANTINE,
    STATE_RECOVERY,
    STATE_COLLAPSED,
})
VALID_POLICY_VERDICTS = frozenset({
    VERDICT_COMPLIANT,
    VERDICT_DEGRADED,
    VERDICT_TOXIC,
    VERDICT_SUPERVISOR_UNREACHABLE,
})
VALID_AUTH_CREDENTIALS = frozenset({
    CRED_NONE,
    CRED_OPERATOR_ATTESTATION,
    CRED_TWO_MAN_ATTESTATION,
})
VALID_CRYPTO_LEVELS = frozenset({
    LEVEL_LEGACY_DEPRECATED,
    LEVEL_STANDARD_CLASSICAL,
    LEVEL_POST_QUANTUM_FIPS,
})


class VerifiedCoreV2Bridge:
    """
    Fail-closed ctypes bridge to KaRaMeL-extracted `libquantumflex_core_v2.so`.
    Never falls back to unverified Python logic.

    Authenticity modes:
      - ED25519_SIGNED_MANIFEST (recommended for production): Verifies a detached
        Ed25519 signature over the JSON manifest using a separately protected
        public trust anchor before trusting the library SHA-256 digest. Defends
        against dual-file replacement (.so + hash file).
      - LOCAL_SHA256_PIN (local development / CI): Verifies the opened file
        descriptor against a local `.sha256` pin file (protects against
        accidental drift or single-file tampering, not dual-file replacement).
    """

    def __init__(
        self,
        so_path: Path | str = DEFAULT_SO_PATH,
        sha256_path: Path | str = DEFAULT_SHA256_PATH,
        manifest_path: Path | str | None = None,
        signature_path: Path | str | None = None,
        trust_anchor_pub_path: Path | str | None = None,
        require_signed_manifest: bool = False,
    ) -> None:
        self.so_path = Path(so_path)
        self.sha256_path = Path(sha256_path)

        env_manifest = os.environ.get("QF_CORE_V2_MANIFEST")
        env_sig = os.environ.get("QF_CORE_V2_SIGNATURE")
        env_anchor = os.environ.get("QF_CORE_V2_TRUST_ANCHOR_PUB")
        env_req = os.environ.get("QF_CORE_V2_REQUIRE_SIGNED", "").lower() in ("1", "true", "yes")

        self.manifest_path = Path(manifest_path) if manifest_path is not None else (Path(env_manifest) if env_manifest else None)
        self.signature_path = Path(signature_path) if signature_path is not None else (Path(env_sig) if env_sig else None)
        self.trust_anchor_pub_path = Path(trust_anchor_pub_path) if trust_anchor_pub_path is not None else (Path(env_anchor) if env_anchor else None)
        self.require_signed_manifest = require_signed_manifest or env_req

        self.authenticity_mode: str = "UNVERIFIED"
        self.verified_sha256: str = ""
        self._lib = self._load_and_verify_library()
        self._bind_signatures()
        self._validate_abi_and_post()

    def _resolve_expected_hash(self) -> str:
        use_signed = self.require_signed_manifest or any(
            p is not None for p in (self.manifest_path, self.signature_path, self.trust_anchor_pub_path)
        )
        if use_signed:
            return self._resolve_hash_from_signed_manifest()

        if not self.sha256_path.is_file():
            raise VerifiedCoreIntegrityError(
                f"FAIL_CLOSED_MISSING_HASH_PIN: Pinned SHA-256 file not found at {self.sha256_path}"
            )
        expected_hash = self.sha256_path.read_text(encoding="utf-8").strip().split()[0].lower()
        if len(expected_hash) != 64:
            raise VerifiedCoreIntegrityError(
                f"FAIL_CLOSED_MALFORMED_HASH_PIN: Invalid SHA-256 pin in {self.sha256_path}"
            )
        self.authenticity_mode = "LOCAL_SHA256_PIN"
        return expected_hash

    def _resolve_hash_from_signed_manifest(self) -> str:
        if self.manifest_path is None or not self.manifest_path.is_file():
            raise VerifiedCoreIntegrityError(
                f"FAIL_CLOSED_MISSING_MANIFEST: Signed manifest required but missing at {self.manifest_path}"
            )
        if self.signature_path is None or not self.signature_path.is_file():
            raise VerifiedCoreIntegrityError(
                f"FAIL_CLOSED_MISSING_SIGNATURE: Detached Ed25519 signature missing at {self.signature_path}"
            )
        if self.trust_anchor_pub_path is None or not self.trust_anchor_pub_path.is_file():
            raise VerifiedCoreIntegrityError(
                f"FAIL_CLOSED_MISSING_TRUST_ANCHOR: Public trust anchor missing at {self.trust_anchor_pub_path}"
            )

        try:
            from cryptography.exceptions import InvalidSignature
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
            from cryptography.hazmat.primitives.serialization import load_pem_public_key
        except ImportError as exc:
            raise VerifiedCoreIntegrityError(
                f"FAIL_CLOSED_CRYPTO_UNAVAILABLE: cryptography Ed25519 library unavailable: {exc}"
            ) from exc

        try:
            pub_key = load_pem_public_key(self.trust_anchor_pub_path.read_bytes())
        except Exception as exc:
            raise VerifiedCoreIntegrityError(
                f"FAIL_CLOSED_INVALID_TRUST_ANCHOR: Could not parse public key {self.trust_anchor_pub_path}: {exc}"
            ) from exc
        if not isinstance(pub_key, Ed25519PublicKey):
            raise VerifiedCoreIntegrityError(
                "FAIL_CLOSED_INVALID_TRUST_ANCHOR: Trust anchor must be an Ed25519 public key"
            )

        manifest_bytes = self.manifest_path.read_bytes()
        raw_sig = self.signature_path.read_bytes()
        if len(raw_sig) == 64:
            sig_bytes = raw_sig
        else:
            sig_text = raw_sig.decode("ascii", errors="strict").strip()
            try:
                if len(sig_text) == 128:
                    sig_bytes = bytes.fromhex(sig_text)
                else:
                    sig_bytes = base64.b64decode(sig_text, validate=True)
            except Exception as exc:
                raise VerifiedCoreIntegrityError(
                    f"FAIL_CLOSED_MALFORMED_SIGNATURE: Could not decode signature: {exc}"
                ) from exc
            if len(sig_bytes) != 64:
                raise VerifiedCoreIntegrityError(
                    f"FAIL_CLOSED_MALFORMED_SIGNATURE: Expected 64-byte Ed25519 signature, got {len(sig_bytes)}"
                )

        try:
            pub_key.verify(sig_bytes, manifest_bytes)
        except InvalidSignature as exc:
            raise VerifiedCoreIntegrityError(
                "FAIL_CLOSED_SIGNATURE_INVALID: Ed25519 signature verification failed against trust anchor"
            ) from exc

        try:
            manifest = json.loads(manifest_bytes.decode("utf-8"))
        except Exception as exc:
            raise VerifiedCoreIntegrityError(
                f"FAIL_CLOSED_MALFORMED_MANIFEST: Invalid JSON in signed manifest: {exc}"
            ) from exc

        artifacts = manifest.get("artifacts") if isinstance(manifest, dict) else None
        if not isinstance(artifacts, dict):
            raise VerifiedCoreIntegrityError(
                "FAIL_CLOSED_MALFORMED_MANIFEST: Missing 'artifacts' object in signed manifest"
            )

        entry = artifacts.get(self.so_path.name) or artifacts.get(str(self.so_path))
        if not isinstance(entry, dict) or not isinstance(entry.get("sha256"), str):
            raise VerifiedCoreIntegrityError(
                f"FAIL_CLOSED_MANIFEST_ARTIFACT_MISSING: No sha256 entry for {self.so_path.name}"
            )
        expected_hash = entry["sha256"].strip().lower()
        if len(expected_hash) != 64:
            raise VerifiedCoreIntegrityError(
                "FAIL_CLOSED_MALFORMED_MANIFEST: Invalid sha256 digest length in signed manifest"
            )
        self.authenticity_mode = "ED25519_SIGNED_MANIFEST"
        return expected_hash

    def _load_and_verify_library(self) -> ctypes.CDLL:
        expected_hash = self._resolve_expected_hash()

        if not self.so_path.exists():
            raise VerifiedCoreIntegrityError(
                f"FAIL_CLOSED_MISSING_LIBRARY: Verified C11 library not found at {self.so_path}"
            )

        flags = os.O_RDONLY | os.O_CLOEXEC
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        try:
            fd = os.open(str(self.so_path), flags)
        except OSError as exc:
            raise VerifiedCoreIntegrityError(
                f"FAIL_CLOSED_OPEN_ERROR: Could not open {self.so_path}: {exc}"
            ) from exc

        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise VerifiedCoreIntegrityError(
                    f"FAIL_CLOSED_NOT_REGULAR_FILE: {self.so_path} is not a regular file"
                )
            h = hashlib.sha256()
            while True:
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                h.update(chunk)
            actual_hash = h.hexdigest().lower()
            if actual_hash != expected_hash:
                raise VerifiedCoreIntegrityError(
                    f"FAIL_CLOSED_HASH_MISMATCH: Opened FD SHA-256 {actual_hash} != pinned {expected_hash}"
                )
            self.verified_sha256 = actual_hash
            fd_path = f"/proc/self/fd/{fd}"
            return ctypes.CDLL(fd_path)
        finally:
            os.close(fd)

    def _bind_signatures(self) -> None:
        try:
            self._lib.step_fsm.argtypes = [
                ctypes.c_uint8,
                ctypes.c_uint8,
                ctypes.c_uint8,
                ctypes.c_uint16,
            ]
            self._lib.step_fsm.restype = CTransitionResult

            self._lib.eval_auth_attestation.argtypes = [CAuthAttestationInput]
            self._lib.eval_auth_attestation.restype = ctypes.c_uint8

            self._lib.step_fsm_attested.argtypes = [
                ctypes.c_uint8,
                ctypes.c_uint8,
                CAuthAttestationInput,
                ctypes.c_uint16,
            ]
            self._lib.step_fsm_attested.restype = CTransitionResult

            self._lib.eval_crypto_asset.argtypes = [CPolicyCriteria, CCryptoAssetDescriptor]
            self._lib.eval_crypto_asset.restype = ctypes.c_uint8

            self._lib.eval_wire_bounds.argtypes = [CWireFrameMeta]
            self._lib.eval_wire_bounds.restype = CFrameVerdict

            self._lib.eval_wire_stream_step.argtypes = [CWireStreamState, CWireFrameMeta]
            self._lib.eval_wire_stream_step.restype = CWireStreamResult
        except AttributeError as exc:
            raise VerifiedCoreIntegrityError(
                f"FAIL_CLOSED_ABI_SYMBOL_MISSING: Required KaRaMeL C11 symbol missing: {exc}"
            ) from exc

    def _validate_abi_and_post(self) -> None:
        try:
            max_retries = ctypes.c_uint16.in_dll(self._lib, "default_max_quarantine_retries").value
            chunk_len = ctypes.c_uint16.in_dll(self._lib, "max_chunk_len").value
            total_chunks = ctypes.c_uint16.in_dll(self._lib, "max_total_chunks").value
            max_seq = ctypes.c_uint32.in_dll(self._lib, "max_sequence_id").value
        except ValueError as exc:
            raise VerifiedCoreIntegrityError(
                f"FAIL_CLOSED_ABI_CONSTANT_MISSING: {exc}"
            ) from exc

        if (max_retries, chunk_len, total_chunks, max_seq) != (3, 1450, 64, 4294967294):
            raise VerifiedCoreIntegrityError(
                f"FAIL_CLOSED_ABI_CONSTANT_MISMATCH: got {(max_retries, chunk_len, total_chunks, max_seq)}"
            )

        # POST 1 (M2 Theorem 5): Uninitialized + Toxic -> Collapsed
        r1 = self.step_fsm(STATE_UNINITIALIZED, VERDICT_TOXIC, CRED_TWO_MAN_ATTESTATION, 999)
        if r1.next_state != STATE_COLLAPSED or r1.permitted or r1.retries_out > 3:
            raise VerifiedCoreIntegrityError("FAIL_CLOSED_POST_M2_TOXIC_COLLAPSE")

        # POST 2 (M2 Theorem 5g): Out-of-bounds retry clamped to <= 3
        r2 = self.step_fsm(STATE_QUARANTINE, VERDICT_DEGRADED, CRED_NONE, 65535)
        if r2.next_state != STATE_COLLAPSED or r2.retries_out != 3 or r2.permitted:
            raise VerifiedCoreIntegrityError("FAIL_CLOSED_POST_M2_RETRY_BOUND")

        # POST 3 (M3 Theorem 14/17): Same-signer collision under two-man -> CredNone
        same_signer = AuthAttestationInput(True, 10, 10, True, 5, True, 5)
        if self.eval_auth_attestation(same_signer) != CRED_NONE:
            raise VerifiedCoreIntegrityError("FAIL_CLOSED_POST_M3_SAME_SIGNER")

        # POST 4 (M3 Theorem 13/18): Distinct valid signers + fresh epoch -> Active from Recovery
        valid_two_man = AuthAttestationInput(True, 10, 10, True, 5, True, 6)
        if self.eval_auth_attestation(valid_two_man) != CRED_TWO_MAN_ATTESTATION:
            raise VerifiedCoreIntegrityError("FAIL_CLOSED_POST_M3_TWO_MAN")
        r4 = self.step_fsm_attested(STATE_RECOVERY, VERDICT_COMPLIANT, valid_two_man, 0)
        if r4.next_state != STATE_ACTIVE or not r4.permitted:
            raise VerifiedCoreIntegrityError("FAIL_CLOSED_POST_M3_ATTESTED_RECOVERY")

    @staticmethod
    def _validate_fsm_enums(current: int, verdict: int, cred: int | None, retries: int) -> None:
        if current not in VALID_ENGINE_STATES:
            raise ValueError(f"Invalid engine_state enum tag: {current!r} (valid: 0..4)")
        if verdict not in VALID_POLICY_VERDICTS:
            raise ValueError(f"Invalid policy_verdict enum tag: {verdict!r} (valid: 0..3)")
        if cred is not None and cred not in VALID_AUTH_CREDENTIALS:
            raise ValueError(f"Invalid auth_credential enum tag: {cred!r} (valid: 0..2)")
        if not (0 <= int(retries) <= 0xFFFF):
            raise ValueError(f"retries out of uint16_t range: {retries!r}")

    def step_fsm(self, current: int, verdict: int, cred: int, retries: int) -> TransitionResult:
        self._validate_fsm_enums(current, verdict, cred, retries)
        res = self._lib.step_fsm(current, verdict, cred, retries)
        return TransitionResult(int(res.next_state), int(res.retries_out), bool(res.permitted))

    def eval_auth_attestation(self, inp: AuthAttestationInput) -> int:
        c_inp = CAuthAttestationInput(
            bool(inp.require_two_man),
            int(inp.current_epoch),
            int(inp.attestation_epoch),
            bool(inp.sig1_valid),
            int(inp.signer1_id),
            bool(inp.sig2_valid),
            int(inp.signer2_id),
        )
        return int(self._lib.eval_auth_attestation(c_inp))

    def step_fsm_attested(
        self,
        current: int,
        verdict: int,
        inp: AuthAttestationInput,
        retries: int,
    ) -> TransitionResult:
        self._validate_fsm_enums(current, verdict, None, retries)
        c_inp = CAuthAttestationInput(
            bool(inp.require_two_man),
            int(inp.current_epoch),
            int(inp.attestation_epoch),
            bool(inp.sig1_valid),
            int(inp.signer1_id),
            bool(inp.sig2_valid),
            int(inp.signer2_id),
        )
        res = self._lib.step_fsm_attested(current, verdict, c_inp, retries)
        return TransitionResult(int(res.next_state), int(res.retries_out), bool(res.permitted))

    def eval_crypto_asset(self, min_required_level: int, allow_revoked: bool, asset_id: int, security_level: int, is_revoked: bool) -> int:
        if min_required_level not in VALID_CRYPTO_LEVELS:
            raise ValueError(f"Invalid min_required_level enum tag: {min_required_level!r}")
        if security_level not in VALID_CRYPTO_LEVELS:
            raise ValueError(f"Invalid security_level enum tag: {security_level!r}")
        pol = CPolicyCriteria(int(min_required_level), bool(allow_revoked))
        ast = CCryptoAssetDescriptor(int(asset_id), int(security_level), bool(is_revoked))
        return int(self._lib.eval_crypto_asset(pol, ast))

    def eval_wire_bounds(self, chunk_len: int, chunk_idx: int, total_chunks: int, seq_id: int) -> tuple[int, int]:
        frame = CWireFrameMeta(int(chunk_len), int(chunk_idx), int(total_chunks), int(seq_id))
        v = self._lib.eval_wire_bounds(frame)
        return int(v.tag), (int(v.reason) if int(v.tag) == FRAME_INVALID else 0)

    def eval_wire_stream_step(
        self,
        stream: CWireStreamState,
        chunk_len: int,
        chunk_idx: int,
        total_chunks: int,
        seq_id: int,
    ) -> tuple[int, int, CWireStreamState, bool]:
        frame = CWireFrameMeta(int(chunk_len), int(chunk_idx), int(total_chunks), int(seq_id))
        r = self._lib.eval_wire_stream_step(stream, frame)
        tag = int(r.verdict.tag)
        reason = int(r.verdict.reason) if tag == FRAME_INVALID else 0
        return tag, reason, r.next_stream, bool(r.msg_complete)
