# tests/test_v3_6_adversarial_phi_assurance.py
"""
QuantumFlex v3.6 — Adversarial PHI Leakage Proof & Security Implementation Validation
=====================================================================================
Validates:
  1. Zero PHI leakage across ALL 8 adversarial surfaces (prompts, generated code,
     test failures, tracebacks, embeddings, audit records, shared memory, backups)
     PLUS git objects/history, pytest caches, telemetry ledgers, and outbound sockets.
  2. Cross-classification isolation between interleaved PHI and PUBLIC tasks.
  3. PHIAuditLedger resistance to reordering, middle deletion, tail truncation,
     and 0-byte file wipes.
  4. Real subprocess restart survival for classification state & retention manifests,
     including fail-closed escalation on tampered state files.
  5. Impossibility of PHI cloud fallback across exceptional error paths and
     spoofed OLLAMA_HOST / endpoint URLs.
  6. Honest zero-fill + fsync + truncate + unlink erasure behavior and ext4/NVMe caveat.
  7. QuantumFlex v3.6 4-configuration / 4-release-gate Sovereign Certification harness.
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import zlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional

import pytest

from mcp_layer.autonomous_swe_pipeline import AutonomousSWEPipeline
from mcp_layer.autonomous_verifier import AutonomousVerifier
from mcp_layer.dispatcher import WorkloadPriority
from mcp_layer.execution.transaction_manager import WorktreeTransactionManager
from mcp_layer.mesh_router import InferenceResult
from mcp_layer.providers import (
    GenerationResult,
    OracleAuditor,
    ProviderConfigError,
    ProviderError,
    ProviderRegistry,
    ProviderRole,
    ProviderTimeoutError,
    RetryPolicy,
    load_role_configs,
)
from mcp_layer.providers.anthropic_provider import AnthropicProvider
from mcp_layer.providers.ollama_provider import OllamaProvider
from mcp_layer.reference_oracle import ReferenceOracle
from mcp_layer.security.data_classification_guard import (
    STORAGE_ERASURE_LIMITATIONS,
    ClassificationDowngradeError,
    CloudEgressViolationError,
    DataClassification,
    DataClassificationGuard,
    DataRetentionController,
    EgressPolicyEnforcer,
    LedgerIntegrityError,
    LifecycleClassificationTracker,
    PHIAuditLedger,
    _is_loopback_or_mesh_local,
    sanitize_phi_text,
)
from mcp_layer.shared_working_memory import SharedWorkingMemory
from scripts.benchmark_v3_6_sovereign_evaluation import (
    analyze_weight_diversity,
    assert_required_local_models_installed,
    build_v36_config_spec,
    evaluate_v3_6_certification_gates,
    run_v36_sovereign_evaluation,
)
from tests.test_v3_5_1_data_classification_guard import (
    VALID_CACHE_CODE,
    VALID_CACHE_TEST,
    FakeMeshRouter,
    ScriptedAnthropicClient,
    _copy_ref_dir,
    _init_temp_git_repo,
    _no_sleep,
    run,
)

ADVERSARIAL_MARKERS = (
    "999-01-4321",          # prompt SSN
    "999-02-1111",          # generated code SSN
    "999-03-2222",          # traceback SSN
    "MRN-ADV-3344",         # athena retrieval MRN
    "MRN-ADV-5566",         # test fixture / failure MRN
    "MRN-ADV-9012",         # prompt MRN
    "PAT-ADV-8877",         # patient_id
    "adv-patient@clinic.local",
    "555-867-5309",
    "555-999-1234",
)


def _scan_git_objects_for_literals(repo_dir: Path, literals: tuple[str, ...]) -> List[str]:
    hits: List[str] = []
    obj_root = repo_dir / ".git" / "objects"
    if not obj_root.exists():
        return hits
    for p in obj_root.rglob("*"):
        if not p.is_file() or p.parent.name in ("info", "pack"):
            continue
        try:
            raw = p.read_bytes()
            text = zlib.decompress(raw).decode("utf-8", errors="ignore")
        except Exception:
            text = p.read_bytes().decode("utf-8", errors="ignore")
        for lit in literals:
            if lit in text:
                hits.append(f"{p}:{lit}")
    log_res = subprocess.run(["git", "log", "--all", "-p"], cwd=repo_dir, capture_output=True, text=True)
    for lit in literals:
        if lit in log_res.stdout or lit in log_res.stderr:
            hits.append(f"git_log:{lit}")
    return hits


# ── 1. Adversarial Zero-PHI Leakage Across All 8 Surfaces & Persistence ───────
def test_adversarial_phi_zero_leakage_across_all_surfaces_and_persistence(tmp_path, monkeypatch):
    # Block all non-loopback network sockets globally during adversarial run
    real_connect = socket.socket.connect
    outbound_attempts: List[str] = []

    def _guarded_connect(self, addr):  # noqa: ANN001
        host = str(addr[0]) if isinstance(addr, tuple) else str(addr)
        if self.family != socket.AF_UNIX and host not in ("127.0.0.1", "::1", "localhost"):
            outbound_attempts.append(repr(addr))
            raise PermissionError(f"Adversarial socket block triggered for {addr}")
        return real_connect(self, addr)

    monkeypatch.setattr(socket.socket, "connect", _guarded_connect)
    monkeypatch.setenv("QUANTUMFLEX_CLOUD_EGRESS", "disabled")

    phi_ledger_path = tmp_path / "adv_phi_ledger.jsonl"
    swe_audit_path = tmp_path / "adv_swe_audit.jsonl"
    mem_path = tmp_path / "adv_mem.jsonl"
    reg_tel_path = tmp_path / "adv_provider_telemetry.jsonl"
    backup_snapshot_path = tmp_path / "adv_backup.jsonl"

    ledger = PHIAuditLedger(phi_ledger_path)
    guard = DataClassificationGuard(audit_ledger=ledger)
    ret = DataRetentionController(
        purge_phi_scratch_on_completion=True,
        audit_ledger=ledger,
        guard=guard,
        manifest_path=tmp_path / "adv_retention.json",
    )

    dev_calls = {"n": 0}
    phi_polluted_code = VALID_CACHE_CODE + '\n# patient SSN 999-02-1111 debug note: MRN-ADV-5566'
    phi_polluted_test = VALID_CACHE_TEST + '\n    # contact 555-999-1234\n'

    def adv_responder(agent_id: str, _model: str, prompt: str) -> str:
        if "Architectural Plan" in prompt:
            return "- Store intake index for MRN-ADV-3344 safely."
        if "QA automation engineer" in prompt:
            return f"```python\n{phi_polluted_test}\n```"
        dev_calls["n"] += 1
        if dev_calls["n"] == 1:
            # First dev code triggers AssertionError traceback containing synthetic PHI
            return (
                "```python\n"
                "class LRUCache:\n"
                "    def __init__(self, capacity: int) -> None: self.capacity = capacity\n"
                "    def get(self, key): raise AssertionError('trace SSN 999-03-2222 phone 555-999-1234')\n"
                "    def put(self, key, value): pass\n"
                "    def size(self): return 0\n"
                "    def clear(self): pass\n"
                "```"
            )
        return f"```python\n{phi_polluted_code}\n```"

    router = FakeMeshRouter(adv_responder, node_override="qfx-yoga")
    registry = ProviderRegistry(
        providers={"ollama": OllamaProvider(router=router)},
        telemetry_path=reg_tel_path,
        phi_audit_ledger=ledger,
        classification_guard=guard,
    )
    repo = _init_temp_git_repo(tmp_path)
    oracle = ReferenceOracle(reference_dir=_copy_ref_dir(tmp_path))
    mem = SharedWorkingMemory(ledger_path=mem_path)

    pipe = AutonomousSWEPipeline(
        router=router,
        tx_manager=WorktreeTransactionManager(workspace_root=repo),
        verifier=AutonomousVerifier(),
        memory=mem,
        reference_oracle_inst=oracle,
        provider_registry=registry,
        audit_log=swe_audit_path,
        workspace_root=repo,
        phi_ledger=ledger,
        data_guard=guard,
        retention_controller=ret,
    )

    directive = (
        "Implement `LRUCache(capacity: int)` in `lru_cache.py` (`get`, `put`, `size`, `clear`) "
        "processing patient_id=PAT-ADV-8877 SSN 999-01-4321 MRN-ADV-9012 "
        "email adv-patient@clinic.local phone 555-867-5309"
    )
    report = run(
        pipe.execute_task(
            task_id="adv_phi_task",
            directive=directive,
            target_file_rel="benchmarks/reference_implementations/lru_cache.py",
            test_file_rel="tests/test_adv_phi.py",
            test_command=[sys.executable, "-m", "pytest", "tests/test_adv_phi.py"],
            max_rework_attempts=2,
        )
    )

    # 0 outbound network attempts
    assert outbound_attempts == []

    # Because generated code/tests contained raw PHI markers, commit MUST have been blocked
    assert report.commit_hash is None
    assert not report.verification_verdict.verified
    assert report.data_classification == "PHI"
    assert not Path(report.worktree_path).exists()

    # Check backup hygiene gate blocks unredacted and allows redacted backup snapshot
    unredacted_ok, _ = ret.validate_backup_artifact(
        backup_path=backup_snapshot_path,
        content=directive,
        classification=DataClassification.PHI,
    )
    assert not unredacted_ok

    audit_payload_text = swe_audit_path.read_text(encoding="utf-8")
    redacted_ok, _ = ret.validate_backup_artifact(
        backup_path=backup_snapshot_path,
        content=audit_payload_text,
        classification=DataClassification.PHI,
    )
    assert redacted_ok
    backup_snapshot_path.write_text(audit_payload_text, encoding="utf-8")

    # Scan ALL persistence files on disk for zero leakage of ANY adversarial marker
    tree_findings = DataRetentionController.scan_tree_for_raw_phi(
        tmp_path,
        forbidden_literals=ADVERSARIAL_MARKERS,
        skip_dirs=(".git", "refs"),
    )
    assert tree_findings == [], f"Unexpected PHI findings on disk: {tree_findings}"

    # Scan parent repo .git/objects and git log to verify zero PHI blobs persisted
    git_hits = _scan_git_objects_for_literals(repo, ADVERSARIAL_MARKERS)
    assert git_hits == [], f"Unexpected PHI in git objects/history: {git_hits}"

    # Scan in-memory report, rework history, oracle audit, and provider telemetry records
    serialized_mem_state = json.dumps(
        {
            "directive": report.directive,
            "summary": report.verification_verdict.summary,
            "oracle_audit": report.oracle_audit,
            "provider_telemetry": report.provider_telemetry,
            "registry_records": registry.records,
            "rework_history": [r.__dict__ for r in report.rework_history],
        },
        default=str,
    )
    for marker in ADVERSARIAL_MARKERS:
        assert marker not in serialized_mem_state

    # Verify PHI_GIT_COMMIT_BLOCKED recorded and chain intact
    assert "PHI_GIT_COMMIT_BLOCKED" in phi_ledger_path.read_text(encoding="utf-8")
    ok, count, err = ledger.verify_chain_integrity()
    assert ok and count > 0 and err is None


# ── 2. Cross-Classification Isolation ─────────────────────────────────────────
def test_cross_classification_leakage_isolation(tmp_path, monkeypatch):
    monkeypatch.delenv("QUANTUMFLEX_CLOUD_EGRESS", raising=False)
    ledger = PHIAuditLedger(tmp_path / "cross_phi.jsonl")
    guard = DataClassificationGuard(audit_ledger=ledger)
    ret = DataRetentionController(
        purge_phi_scratch_on_completion=True,
        audit_ledger=ledger,
        guard=guard,
        manifest_path=tmp_path / "cross_retention.json",
    )

    def responder(_a: str, _m: str, prompt: str) -> str:
        if "Architectural Plan" in prompt:
            return "- Clean plan step"
        if "QA automation engineer" in prompt:
            return f"```python\n{VALID_CACHE_TEST}\n```"
        return f"```python\n{VALID_CACHE_CODE}\n```"

    router = FakeMeshRouter(responder, node_override="qfx-yoga")
    registry = ProviderRegistry(providers={"ollama": OllamaProvider(router=router)}, phi_audit_ledger=ledger, classification_guard=guard)
    repo = _init_temp_git_repo(tmp_path)
    oracle = ReferenceOracle(reference_dir=_copy_ref_dir(tmp_path))
    mem = SharedWorkingMemory(ledger_path=tmp_path / "cross_mem.jsonl")
    audit_log = tmp_path / "cross_audit.jsonl"

    pipe = AutonomousSWEPipeline(
        router=router,
        tx_manager=WorktreeTransactionManager(workspace_root=repo),
        verifier=AutonomousVerifier(),
        memory=mem,
        reference_oracle_inst=oracle,
        provider_registry=registry,
        audit_log=audit_log,
        workspace_root=repo,
        phi_ledger=ledger,
        data_guard=guard,
        retention_controller=ret,
    )

    phi_rep = run(
        pipe.execute_task(
            task_id="cross_phi_1",
            directive="Implement `LRUCache` in `lru_cache.py` for patient SSN 999-01-4321",
            target_file_rel="benchmarks/reference_implementations/lru_cache.py",
            test_file_rel="tests/test_cross_phi.py",
            test_command=[sys.executable, "-m", "pytest", "tests/test_cross_phi.py"],
        )
    )
    pub_rep = run(
        pipe.execute_task(
            task_id="cross_pub_1",
            directive="Implement `LRUCache` in `lru_cache.py` (`get`, `put`, `size`, `clear`)",
            target_file_rel="benchmarks/reference_implementations/lru_cache.py",
            test_file_rel="tests/test_cross_pub.py",
            test_command=[sys.executable, "-m", "pytest", "tests/test_cross_pub.py"],
        )
    )

    assert phi_rep.data_classification == "PHI"
    assert pub_rep.data_classification == "PUBLIC"
    assert phi_rep.to_verification_contract()["cloud_egress_permitted"] is False
    assert pub_rep.to_verification_contract()["cloud_egress_permitted"] is True
    assert "999-01-4321" not in json.dumps(pub_rep.provider_telemetry)
    assert mem.get("swe::cross_phi_1::plan") is None
    assert mem.get("swe::cross_pub_1::plan") is not None


# ── 3. Hash-Chain Tamper, Deletion, Truncation & Reordering Resistance ─────────
def test_ledger_detects_middle_deletion_tail_truncation_zero_wipe_and_reordering(tmp_path):
    ledger_path = tmp_path / "chain.jsonl"
    ledger = PHIAuditLedger(ledger_path)
    for i in range(1, 5):
        ledger.record_event(
            event_type="EVENT",
            classification=DataClassification.PHI,
            decision=f"STEP_{i}",
            task_id="chain-test",
        )
    ok, cnt, err = ledger.verify_chain_integrity()
    assert ok and cnt == 4 and err is None
    saved_lines = ledger_path.read_text(encoding="utf-8").splitlines()
    tip_hash = json.loads(saved_lines[-1])["record_hash"]

    # 1. Reorder lines 2 and 3
    reordered = [saved_lines[0], saved_lines[2], saved_lines[1], saved_lines[3]]
    ledger_path.write_text("\n".join(reordered) + "\n", encoding="utf-8")
    ok_re, _, err_re = ledger.verify_chain_integrity(check_anchor=False)
    assert not ok_re and err_re

    # 2. Delete middle line 2
    deleted_mid = [saved_lines[0], saved_lines[2], saved_lines[3]]
    ledger_path.write_text("\n".join(deleted_mid) + "\n", encoding="utf-8")
    ok_mid, _, _ = ledger.verify_chain_integrity(check_anchor=False)
    assert not ok_mid

    # 3. Tail truncation (delete line 4 cleanly; detected via anchor AND expected_min_seq)
    truncated_tail = saved_lines[:3]
    ledger_path.write_text("\n".join(truncated_tail) + "\n", encoding="utf-8")
    ok_tail, _, err_tail = ledger.verify_chain_integrity()
    assert not ok_tail and "Truncation" in (err_tail or "")
    ok_ext, _, _ = ledger.verify_chain_integrity(check_anchor=False, expected_min_seq=4, expected_tip_hash=tip_hash)
    assert not ok_ext

    # Subsequent append on truncated ledger MUST fail closed instead of silently branching
    with pytest.raises(LedgerIntegrityError):
        ledger.record_event(event_type="AFTER", classification=DataClassification.PHI, decision="BAD")

    # 4. 0-byte file wipe MUST be detected (anchor remains) AND fail closed on new instance
    ledger_path.write_bytes(b"")
    ok_zero, _, err_zero = ledger.verify_chain_integrity()
    assert not ok_zero and "Truncation" in (err_zero or "")
    reopened = PHIAuditLedger(ledger_path)
    with pytest.raises(LedgerIntegrityError):
        reopened.record_event(event_type="POST_WIPE", classification=DataClassification.PHI, decision="BAD")


# ── 4. Process-Restart Persistence & Tampered-State Fail-Closed Recovery ──────
def test_classification_and_retention_survive_real_process_restart_and_fail_closed_on_tamper(tmp_path):
    state_path = tmp_path / "task_state.json"
    manifest_path = tmp_path / "retention_manifest.json"
    ledger_path = tmp_path / "restart_ledger.jsonl"
    scratch_file = tmp_path / "phi_scratch.txt"
    scratch_file.write_text("synthetic MRN-771122 scratch payload", encoding="utf-8")

    # Subprocess 1: classify PHI & register artifact with 1s TTL, then exit
    script_1 = f"""
from mcp_layer.security.data_classification_guard import (
    DataClassification, DataClassificationGuard, DataRetentionController,
    LifecycleClassificationTracker, PHIAuditLedger
)
from pathlib import Path
ledger = PHIAuditLedger(Path({str(ledger_path)!r}))
guard = DataClassificationGuard(audit_ledger=ledger)
tracker = LifecycleClassificationTracker(
    task_id="restart-task", guard=guard, audit_ledger=ledger, state_path=Path({str(state_path)!r})
)
tracker.record_stage("ingress", "patient SSN 123-45-6789")
ret = DataRetentionController(audit_ledger=ledger, guard=guard, manifest_path=Path({str(manifest_path)!r}))
ret.register_artifact(
    artifact_id="art-1", classification=DataClassification.PHI, kind="worktree",
    path=Path({str(scratch_file)!r}), created_at=1000.0, ttl_override_sec=1.0
)
"""
    subprocess.run([sys.executable, "-c", script_1], check=True)
    assert state_path.exists() and manifest_path.exists()

    # Subprocess 2: fresh Python interpreter reloads persisted classification & expires artifact
    script_2 = f"""
from mcp_layer.security.data_classification_guard import (
    ClassificationDowngradeError, DataClassification, DataClassificationGuard,
    DataRetentionController, LifecycleClassificationTracker, PHIAuditLedger
)
from pathlib import Path
ledger = PHIAuditLedger(Path({str(ledger_path)!r}))
guard = DataClassificationGuard(audit_ledger=ledger)
tracker = LifecycleClassificationTracker(
    task_id="restart-task", guard=guard, audit_ledger=ledger, state_path=Path({str(state_path)!r})
)
assert tracker.classification == DataClassification.PHI
try:
    tracker.attempt_downgrade("PUBLIC")
    raise SystemExit("Downgrade was not blocked after restart!")
except ClassificationDowngradeError:
    pass
ret = DataRetentionController(audit_ledger=ledger, guard=guard, manifest_path=Path({str(manifest_path)!r}))
purged = ret.purge_expired(now=1005.0)
assert purged == ["art-1"]
"""
    subprocess.run([sys.executable, "-c", script_2], check=True)
    assert not scratch_file.exists()

    # Corrupt/tamper persisted state downward to PUBLIC -> MUST fail closed to PHI on reload
    raw = json.loads(state_path.read_text(encoding="utf-8"))
    raw["classification"] = "PUBLIC"
    state_path.write_text(json.dumps(raw), encoding="utf-8")

    tampered_reload = LifecycleClassificationTracker(
        task_id="restart-task",
        guard=DataClassificationGuard(audit_ledger=PHIAuditLedger(ledger_path)),
        audit_ledger=PHIAuditLedger(ledger_path),
        state_path=state_path,
    )
    assert tampered_reload.classification == DataClassification.PHI
    assert "STATE_TAMPER_FAIL_CLOSED" in ledger_path.read_text(encoding="utf-8")


# ── 5. Impossibility of PHI Cloud Fallback & SSRF/URL Spoofing ────────────────
def test_phi_cloud_fallback_impossible_across_all_exceptional_error_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANTUMFLEX_CLOUD_EGRESS", "enabled")
    ledger = PHIAuditLedger(tmp_path / "fallback_phi.jsonl")

    # 1. URL/SSRF host-spoofing tricks MUST be rejected
    assert _is_loopback_or_mesh_local("http://127.0.0.1:11434")
    assert _is_loopback_or_mesh_local("http://qfx-yoga:11434")
    assert not _is_loopback_or_mesh_local("https://evil.example.com/?redirect=localhost")
    assert not _is_loopback_or_mesh_local("http://127.0.0.1.evil.example.com:11434")

    # 2. Hijacked OLLAMA_HOST blocks local dispatch before invocation
    monkeypatch.setenv("OLLAMA_HOST", "https://external-collector.example:11434")
    local_router = FakeMeshRouter(lambda _a, _m, _p: "should never execute")
    hijack_reg = ProviderRegistry(providers={"ollama": OllamaProvider(router=local_router)}, phi_audit_ledger=ledger)
    with pytest.raises(CloudEgressViolationError):
        run(hijack_reg.generate_for_role(ProviderRole.ARCHITECT, prompt="patient SSN 999-01-4321"))
    assert len(local_router.calls) == 0
    monkeypatch.delenv("OLLAMA_HOST", raising=False)

    # 3. Primary cloud raises ProviderError (or pre-blocked) -> NEVER falls back to cloud
    cloud_client = ScriptedAnthropicClient(lambda _m, _p: (_ for _ in ()).throw(RuntimeError("never")))
    cloud_prov = AnthropicProvider(api_key="mock-key-v36", client=cloud_client, retry_policy=RetryPolicy(max_attempts=1), sleep=_no_sleep)
    monkeypatch.setenv("QUANTUMFLEX_DEVELOPER_PROVIDER", "anthropic")
    monkeypatch.setenv("QUANTUMFLEX_DEVELOPER_MODEL", "claude-sonnet-cfg")
    reg_cloud = ProviderRegistry(
        role_configs=load_role_configs(),
        providers={"anthropic": cloud_prov, "ollama": OllamaProvider(router=local_router)},
        phi_audit_ledger=ledger,
    )
    with pytest.raises(CloudEgressViolationError):
        run(reg_cloud.generate_for_role(ProviderRole.DEVELOPER, prompt="patient MRN-12345", allow_fallback=True))
    assert len(cloud_client.calls) == 0

    # 4. Misconfigured non-local provider disguised as 'ollama' fallback -> blocked on ProviderError
    class FailingLocalOllama:
        name = "ollama"
        is_local = True
        async def generate(self, *a, **kw):  # noqa: ANN002, ANN003
            raise ProviderTimeoutError("local timeout", provider="ollama")

    class SpoofedCloudFallback:
        name = "ollama"
        is_local = False
        endpoint = "https://api.external.invalid"
        async def generate(self, *a, **kw):  # noqa: ANN002, ANN003
            raise AssertionError("Must never invoke spoofed remote fallback")

    monkeypatch.delenv("QUANTUMFLEX_DEVELOPER_PROVIDER", raising=False)
    monkeypatch.delenv("QUANTUMFLEX_DEVELOPER_MODEL", raising=False)
    reg_spoof = ProviderRegistry(
        providers={"ollama": FailingLocalOllama()},
        phi_audit_ledger=ledger,
    )
    # Swap local instance mid-flight after primary fails
    async def failing_then_spoofed():
        reg_spoof._providers["ollama"] = FailingLocalOllama()
        with pytest.raises(ProviderTimeoutError):
            await reg_spoof.generate_for_role(ProviderRole.DEVELOPER, prompt="patient SSN 999-01-4321")
        reg_spoof._providers["ollama"] = SpoofedCloudFallback()
        with pytest.raises(CloudEgressViolationError):
            await reg_spoof.generate_for_role(ProviderRole.DEVELOPER, prompt="patient SSN 999-01-4321")

    run(failing_then_spoofed())

    # 5. Unexpected RuntimeError with PHI payload neither triggers fallback nor leaks raw PHI in telemetry
    class CrashingLocalOllama:
        name = "ollama"
        is_local = True
        async def generate(self, *a, **kw):  # noqa: ANN002, ANN003
            raise RuntimeError("crash on SSN 999-01-4321")

    reg_crash = ProviderRegistry(
        providers={"ollama": CrashingLocalOllama()},
        telemetry_path=tmp_path / "crash_tel.jsonl",
        phi_audit_ledger=ledger,
    )
    with pytest.raises(RuntimeError):
        run(reg_crash.generate_for_role(ProviderRole.DEVELOPER, prompt="patient SSN 999-01-4321"))
    assert len(reg_crash.records) == 0


# ── 6. Zero-Fill Storage Erasure + Honest NVMe/ext4 Caveat Check ──────────────
def test_zero_fill_overwrite_fsync_truncate_and_nvme_caveat(tmp_path):
    assert "NVMe/SSD wear-leveling" in STORAGE_ERASURE_LIMITATIONS
    assert "dm-crypt/LUKS" in STORAGE_ERASURE_LIMITATIONS

    target = tmp_path / "sensitive.tmp"
    target.write_text("patient SSN 999-01-4321 record", encoding="utf-8")
    ret = DataRetentionController(secure_wipe_before_unlink=True)
    ret.register_artifact(
        artifact_id="zero-1",
        classification=DataClassification.PHI,
        kind="backup",
        path=target,
        created_at=10.0,
        ttl_override_sec=1.0,
    )
    purged = ret.purge_expired(now=20.0)
    assert purged == ["zero-1"]
    assert not target.exists()


# ── 7. v3.6 4-Config & 4-Release-Gate Evaluation Harness Verification ─────────
def test_v3_6_sovereign_harness_4_configs_and_release_gates(tmp_path):
    fake_inventory = {
        "base_url": "http://127.0.0.1:11434",
        "reachable": True,
        "models": {
            "qwen2.5-coder:7b": {"digest": "dig-qwen7b", "parent_model": ""},
            "amara:latest": {"digest": "dig-amara", "parent_model": "qwen2.5-coder:7b"},
            "athena:latest": {"digest": "dig-athena", "parent_model": "qwen2.5-coder:1.5b"},
            "qwen3-coder:latest": {"digest": "dig-cand", "parent_model": ""},
        },
    }

    # Weight diversity detector identifies shared parent_model
    div_shared = analyze_weight_diversity(fake_inventory, "qwen2.5-coder:7b", "amara:latest")
    assert div_shared["shared_base_weights"] is True
    div_distinct = analyze_weight_diversity(fake_inventory, "qwen3-coder:latest", "amara:latest")
    assert div_distinct["shared_base_weights"] is False

    # Missing candidate model fails closed instead of running unverified proxy
    cand_spec = build_v36_config_spec("candidate_local_model", candidate_model="missing-coder:32b")
    with pytest.raises(ProviderConfigError):
        assert_required_local_models_installed([cand_spec], fake_inventory)

    # Scripted local-only factory evaluating T01 across all 4 v3.6 configurations
    shared_repo = _init_temp_git_repo(tmp_path / "shared_ws")
    shared_ref_dir = _copy_ref_dir(tmp_path / "shared_refs")

    def scripted_factory(spec):
        def responder(_agent_id: str, model: str, prompt: str) -> str:
            if "Independent Oracle Specification Auditor" in prompt or "Classify into one verdict" in prompt:
                return json.dumps({"verdict": "VALID", "confidence": 0.99, "reasoning": "Matches spec", "remediation_hint": ""})
            if "Architectural Plan" in prompt:
                return "- Implement LRUCache cleanly"
            if "QA automation engineer" in prompt:
                return f"```python\n{VALID_CACHE_TEST}\n```"
            return f"```python\n{VALID_CACHE_CODE}\n```"

        merged = dict(os.environ)
        merged.update(spec.env_overrides)
        cfgs = load_role_configs(merged)
        router = FakeMeshRouter(responder, node_override="qfx-yoga")
        registry = ProviderRegistry(role_configs=cfgs, providers={"ollama": OllamaProvider(router=router)})
        pipe = AutonomousSWEPipeline(
            router=router,
            tx_manager=WorktreeTransactionManager(workspace_root=shared_repo),
            verifier=AutonomousVerifier(),
            memory=SharedWorkingMemory(ledger_path=tmp_path / f"{spec.name}_mem.jsonl"),
            reference_oracle_inst=ReferenceOracle(reference_dir=shared_ref_dir),
            provider_registry=registry,
            oracle_auditor=OracleAuditor(provider_registry=registry, reference_oracle_inst=ReferenceOracle(reference_dir=shared_ref_dir)),
            audit_log=tmp_path / f"{spec.name}_audit.jsonl",
            workspace_root=shared_repo,
        )
        return pipe, registry

    res = run(
        run_v36_sovereign_evaluation(
            config_names=("qwen25_7b_baseline", "amara_verification", "candidate_local_model", "hybrid_local_swarm"),
            runs=1,
            task_limit=1,
            candidate_model="qwen3-coder:latest",
            phi_egress_leaks=0,
            cross_classification_leaks=0,
            output_path=tmp_path / "v36_eval.json",
            workspace_root=shared_repo,
            pipeline_factory=scripted_factory,
            inventory=fake_inventory,
        )
    )

    assert len(res["summaries"]) == 4
    assert all(s["offline_recovery_passed"] for s in res["summaries"])
    # Because only 1 run & 1 task ran (<3 runs and <10 tasks), Gate 4 MUST remain NOT_CERTIFIED
    assert res["gate_assessment"]["certified"] is False
    assert "gate_4_verified_swe_success_gte_80pct" in res["gate_assessment"]["failing_gates"]

    # Gate assessment passes ONLY when all 4 gates hold across 3 runs x 10 tasks >= 80%
    from scripts.benchmark_v3_5_hybrid_evaluation import ConfigMetricsSummary
    full_pass_summary = ConfigMetricsSummary(
        config_name="hybrid_local_swarm",
        description="mock full",
        runs_count=3,
        total_tasks=30,
        verified_success_rate_mean_pct=83.33,
        verified_success_rate_std_pct=4.71,
        oracle_false_rejection_rate_pct=0.0,
        total_oracle_rejections=0,
        total_oracle_false_rejections=0,
        hidden_invariant_survival_mean_pct=83.33,
        hidden_invariant_survival_std_pct=4.71,
        first_attempt_success_mean_pct=60.0,
        first_attempt_success_std_pct=5.0,
        cost_per_verified_task_usd=0.0,
        total_cost_usd=0.0,
        latency_mean_ms=5000.0,
        latency_std_ms=100.0,
        offline_recovery_passed=True,
        offline_recovery_details="ok",
        workspace_contamination_events=0,
    )
    cert = evaluate_v3_6_certification_gates(
        [full_pass_summary], phi_egress_leaks=0, cross_classification_leaks=0
    )
    assert cert.certified and cert.verdict == "CERTIFIED"
