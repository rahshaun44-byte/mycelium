# tests/test_v3_5_1_data_classification_guard.py
"""
QuantumFlex v3.5.1 — Sovereign Data Protection & Local Intelligence Enforcement Tests
=====================================================================================
Verifies:
  1. DataClassificationGuard (4-tier hierarchy + fail-closed uncertainty escalation).
  2. EgressPolicyEnforcer deployment matrix (PUBLIC, INTERNAL, CONFIDENTIAL, PHI).
  3. Monotonic full-lifecycle propagation across all 9 surfaces + downgrade blocking.
  4. LocalModelPolicy approved local models & compute nodes (qfx-yoga, g6pro; Pixel excluded).
  5. PHIAuditLedger SHA-256 tamper-evident hash chaining + automatic PHI scrubbing.
  6. DataRetentionController TTL purge, zero-fill secure wipe, backup & embedding hygiene.
  7. ProviderRegistry, OracleAuditor, and AutonomousSWEPipeline end-to-end enforcement.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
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
    OracleAuditor,
    OracleVerdict,
    ProviderRegistry,
    ProviderRole,
    RetryPolicy,
    load_role_configs,
)
from mcp_layer.providers.anthropic_provider import AnthropicProvider
from mcp_layer.providers.ollama_provider import OllamaProvider
from mcp_layer.reference_oracle import ReferenceOracle
from mcp_layer.security.data_classification_guard import (
    DEFAULT_APPROVED_PHI_NODES,
    DEFAULT_RESTRICTED_IDENTITY_ONLY_NODES,
    ClassificationDowngradeError,
    CloudEgressViolationError,
    DataClassification,
    DataClassificationGuard,
    DataRetentionController,
    EgressPolicyEnforcer,
    LifecycleClassificationTracker,
    LocalModelPolicy,
    LocalPolicyViolationError,
    PHIAuditLedger,
    sanitize_phi_text,
)
from mcp_layer.shared_working_memory import SharedWorkingMemory

FAST_RETRY = RetryPolicy(max_attempts=2, base_delay_sec=0.0, max_delay_sec=0.0, jitter=0.0)

VALID_CACHE_CODE = """
class LRUCache:
    def __init__(self, capacity: int) -> None:
        self.capacity = capacity
        self._data = {}

    def get(self, key):
        if key not in self._data:
            return None
        val = self._data.pop(key)
        self._data[key] = val
        return val

    def put(self, key, value) -> None:
        if self.capacity <= 0:
            return
        if key in self._data:
            self._data.pop(key)
        elif len(self._data) >= self.capacity:
            oldest = next(iter(self._data))
            self._data.pop(oldest)
        self._data[key] = value

    def size(self) -> int:
        return len(self._data)

    def clear(self) -> None:
        self._data.clear()
""".strip()

DEFECTIVE_CACHE_CODE = """
class LRUCache:
    def __init__(self, capacity: int) -> None:
        self.capacity = capacity
        self._data = {}

    def get(self, key):
        return None

    def put(self, key, value) -> None:
        pass

    def size(self) -> int:
        return 0

    def clear(self) -> None:
        pass
""".strip()

VALID_CACHE_TEST = """
def test_lru_basic():
    c = LRUCache(2)
    c.put("a", 1)
    c.put("b", 2)
    assert c.get("a") == 1
    c.put("c", 3)
    assert c.get("b") is None
    assert c.size() == 2
""".strip()


def run(coro):
    return asyncio.run(coro)


async def _no_sleep(_s: float) -> None:
    return None


def _msg(text: str, model: str) -> Any:
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=text)],
        model=model,
        stop_reason="end_turn",
        usage=SimpleNamespace(input_tokens=40, output_tokens=20),
    )


class ScriptedAnthropicClient:
    def __init__(self, responder: Callable[[str, str], Any]) -> None:
        self._responder = responder
        self.calls: List[Dict[str, Any]] = []
        self.messages = self

    async def create(self, *, model, max_tokens, messages, system=None, timeout=None):  # noqa: ANN001
        prompt = messages[0]["content"]
        self.calls.append({"model": model, "prompt": prompt, "system": system})
        return self._responder(model, prompt)


class FakeMeshRouter:
    def __init__(
        self,
        responder: Callable[[str, str, str], str],
        *,
        node_override: Optional[str] = None,
    ) -> None:
        self._responder = responder
        self._node_override = node_override
        self.calls: List[Dict[str, Any]] = []
        self.registry = SimpleNamespace(refresh_once=self._noop)

    async def _noop(self) -> None:
        return None

    async def dispatch_inference(
        self,
        agent_id: str,
        prompt: str,
        priority: WorkloadPriority = WorkloadPriority.INTERACTIVE_IDE,
        requested_model: Optional[str] = None,
        system_prompt: Optional[str] = None,
        timeout_sec: Optional[float] = None,
        options: Optional[Dict[str, Any]] = None,
    ) -> InferenceResult:
        model = requested_model or "qwen2.5-coder:7b"
        self.calls.append({"agent_id": agent_id, "priority": priority, "model": model, "prompt": prompt})
        text = self._responder(agent_id, model, prompt)
        default_node = "qfx-yoga" if priority in (WorkloadPriority.ATHENA_RAG, WorkloadPriority.AGENT_EXECUTION) else "g6pro"
        return InferenceResult(
            status="OK",
            target_node=self._node_override or default_node,
            model=model,
            response_text=text,
            latency_ms=4.0,
            tokens_evaluated=15,
            eval_duration_ms=2.0,
        )


def _init_temp_git_repo(base: Path) -> Path:
    repo = base / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@quantumflex.local"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "QuantumFlex Test"], cwd=repo, check=True, capture_output=True)
    (repo / "README.md").write_text("temp repo\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".worktrees/\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md", ".gitignore"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    return repo


def _copy_ref_dir(tmp_path: Path) -> Path:
    src_ref = Path("/home/quant/mycelium/benchmarks/reference_implementations")
    dst_ref = tmp_path / "refs"
    dst_ref.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src_ref / "lru_cache.py", dst_ref / "lru_cache.py")
    return dst_ref


# ── 1. DataClassificationGuard & Fail-Closed Behavior ─────────────────────────
def test_data_classification_guard_tiers_and_fail_closed(tmp_path, monkeypatch):
    ledger = PHIAuditLedger(tmp_path / "phi_ledger.jsonl")
    guard = DataClassificationGuard(audit_ledger=ledger)

    pub = guard.classify("Implement an LRU cache utility with get and put")
    assert pub.classification == DataClassification.PUBLIC
    assert not pub.phi_detected

    internal = guard.classify("Deploy INTERNAL_ONLY benchmark pipeline on qfx-yoga")
    assert internal.classification == DataClassification.INTERNAL

    conf = guard.classify("Contains CONFIDENTIAL trade secret architecture specification")
    assert conf.classification == DataClassification.CONFIDENTIAL

    phi_ssn = guard.classify("Parse intake form for patient SSN 123-45-6789")
    assert phi_ssn.classification == DataClassification.PHI
    assert phi_ssn.phi_detected

    phi_mrn = guard.classify("Extract HL7 record for MRN-884421 with ICD-10 E11.9")
    assert phi_mrn.classification == DataClassification.PHI

    # Invalid/ambiguous explicit label fails closed upward to PHI
    invalid_label = guard.classify("plain benchmark task", declared_classification="HIPAA_MAYBE")
    assert invalid_label.classification == DataClassification.PHI
    assert invalid_label.uncertain

    # Strict unlabeled fail-closed mode elevates unlabeled uncertain text
    strict_guard = DataClassificationGuard(fail_closed_unlabeled=True, audit_ledger=ledger)
    uncertain = strict_guard.classify("Unclassified patient unknown sensitivity payload")
    assert uncertain.classification in (DataClassification.CONFIDENTIAL, DataClassification.PHI)

    # Healthcare environment defaults
    monkeypatch.setenv("QF_PHI_MODE", "enabled")
    env_guard = DataClassificationGuard(audit_ledger=ledger)
    assert env_guard.classify("Simple arithmetic helper").classification == DataClassification.PHI


# ── 2. EgressPolicyEnforcer Deployment Matrix ─────────────────────────────────
def test_egress_policy_matrix_blocks_regulated_cloud_egress(tmp_path, monkeypatch):
    ledger = PHIAuditLedger(tmp_path / "egress_ledger.jsonl")
    enforcer = EgressPolicyEnforcer(audit_ledger=ledger)

    # PUBLIC: local ok; cloud ok only when QUANTUMFLEX_CLOUD_EGRESS enabled (or non-PHI explicit)
    d_pub_local = enforcer.evaluate(
        DataClassification.PUBLIC, provider_name="ollama", is_local=True, endpoint="http://127.0.0.1:11434"
    )
    assert d_pub_local.allowed

    monkeypatch.setenv("QUANTUMFLEX_CLOUD_EGRESS", "enabled")
    d_pub_cloud = enforcer.evaluate(
        DataClassification.PUBLIC, provider_name="anthropic", is_local=False, endpoint="https://api.anthropic.com"
    )
    assert d_pub_cloud.allowed
    assert d_pub_cloud.cloud_fallback_permitted

    # INTERNAL: local ok; cloud blocked unless allow_internal_cloud=True
    with pytest.raises(CloudEgressViolationError):
        enforcer.evaluate(
            DataClassification.INTERNAL, provider_name="anthropic", is_local=False, endpoint="https://api.anthropic.com"
        )
    enforcer_int_ok = EgressPolicyEnforcer(audit_ledger=ledger, allow_internal_cloud=True)
    d_int_cloud = enforcer_int_ok.evaluate(
        DataClassification.INTERNAL, provider_name="anthropic", is_local=False, endpoint="https://api.anthropic.com"
    )
    assert d_int_cloud.allowed

    # CONFIDENTIAL: prohibited from cloud by default even if QUANTUMFLEX_CLOUD_EGRESS=enabled
    with pytest.raises(CloudEgressViolationError):
        enforcer.evaluate(
            DataClassification.CONFIDENTIAL, provider_name="anthropic", is_local=False, endpoint="https://api.anthropic.com"
        )

    # PHI: ALWAYS prohibited from cloud and NEVER permits cloud fallback — even if flags forced True
    permissive = EgressPolicyEnforcer(audit_ledger=ledger, allow_internal_cloud=True, allow_confidential_cloud=True)
    with pytest.raises(CloudEgressViolationError):
        permissive.evaluate(
            DataClassification.PHI, provider_name="anthropic", is_local=False, endpoint="https://api.anthropic.com"
        )
    with pytest.raises(CloudEgressViolationError):
        # Reject remote WAN endpoint even if provider claims local name
        permissive.evaluate(
            DataClassification.PHI, provider_name="ollama", is_local=True, endpoint="https://evil-relay.example.com"
        )
    d_phi_local = permissive.evaluate(
        DataClassification.PHI, provider_name="ollama", is_local=True, endpoint="http://127.0.0.1:11434"
    )
    assert d_phi_local.allowed
    assert d_phi_local.cloud_fallback_permitted is False

    ok, count, err = ledger.verify_chain_integrity()
    assert ok and count >= 4 and err is None


# ── 3. Monotonic Full-Lifecycle Propagation & Downgrade Blocking ──────────────
def test_lifecycle_monotonic_propagation_and_downgrade_rejection(tmp_path):
    ledger = PHIAuditLedger(tmp_path / "lifecycle.jsonl")
    guard = DataClassificationGuard(audit_ledger=ledger)
    tracker = LifecycleClassificationTracker(task_id="task-mono-1", guard=guard, audit_ledger=ledger)

    # All 9 lifecycle surfaces advancing monotonically
    assert tracker.record_stage("ingress", "Utility helper", actor="user") == DataClassification.PUBLIC
    assert tracker.record_stage("model_request", "Plan prompt", actor="pipeline") == DataClassification.PUBLIC
    assert tracker.record_stage("athena_retrieval", "INTERNAL_ONLY mesh note on qfx-yoga", actor="athena") == DataClassification.INTERNAL
    assert tracker.record_stage("generated_code", "CONFIDENTIAL trade secret billing rule", actor="developer") == DataClassification.CONFIDENTIAL
    assert tracker.record_stage("test_fixture", "patient SSN 123-45-6789 fixture", actor="qa") == DataClassification.PHI
    # Subsequent clean PUBLIC/INTERNAL payloads NEVER downgrade PHI
    assert tracker.record_stage("traceback", "AssertionError: 1 != 2", actor="runner") == DataClassification.PHI
    assert tracker.record_stage("embedding", "benign summary", actor="embedder") == DataClassification.PHI
    assert tracker.record_stage("shared_memory", "status ok", actor="memory") == DataClassification.PHI
    assert tracker.record_stage("audit_log", "entry", actor="audit") == DataClassification.PHI
    assert tracker.record_stage("backup", "snapshot", actor="backup") == DataClassification.PHI

    # Explicit downgrade attempt by AI or pipeline raises ClassificationDowngradeError
    with pytest.raises(ClassificationDowngradeError):
        tracker.attempt_downgrade("PUBLIC", actor="rogue_ai_model")

    assert tracker.downgrade_attempts == 1
    assert tracker.classification == DataClassification.PHI
    content = ledger.ledger_path.read_text(encoding="utf-8")
    assert "DOWNGRADE_BLOCKED" in content
    assert "123-45-6789" not in content


# ── 4. LocalModelPolicy Approved Models & Node Governance ─────────────────────
def test_local_model_policy_node_and_model_enforcement(tmp_path):
    ledger = PHIAuditLedger(tmp_path / "local_policy.jsonl")
    policy = LocalModelPolicy(audit_ledger=ledger)

    assert "qfx-yoga" in DEFAULT_APPROVED_PHI_NODES
    assert "g6pro" in DEFAULT_APPROVED_PHI_NODES
    assert "qfx-pixel" in DEFAULT_RESTRICTED_IDENTITY_ONLY_NODES

    # Approved local PHI models on approved nodes succeed
    dec_yoga = policy.validate(
        DataClassification.PHI,
        provider_name="ollama",
        is_local=True,
        model_name="qwen2.5-coder:7b",
        target_node="qfx-yoga",
    )
    assert dec_yoga.allowed

    dec_g6 = policy.validate(
        DataClassification.PHI,
        provider_name="ollama",
        is_local=True,
        model_name="athena:latest",
        target_node="g6pro",
    )
    assert dec_g6.allowed

    # Mobile/identity node Pixel is excluded from PHI primary compute
    with pytest.raises(LocalPolicyViolationError):
        policy.validate(
            DataClassification.PHI,
            provider_name="ollama",
            is_local=True,
            model_name="qwen2.5-coder:7b",
            target_node="qfx-pixel",
        )

    # Unapproved local model rejected for PHI
    with pytest.raises(LocalPolicyViolationError):
        policy.validate(
            DataClassification.PHI,
            provider_name="ollama",
            is_local=True,
            model_name="untrusted-random-model:latest",
            target_node="qfx-yoga",
        )


# ── 5. PHIAuditLedger Tamper Detection & Scrubbing ────────────────────────────
def test_phi_audit_ledger_hash_chain_and_tamper_detection(tmp_path):
    ledger_path = tmp_path / "tamper.jsonl"
    ledger = PHIAuditLedger(ledger_path)

    ledger.record_event(
        event_type="INGRESS_CLASSIFICATION",
        classification=DataClassification.PHI,
        decision="CLASSIFIED",
        task_id="t1",
        reason="Detected patient SSN 123-45-6789 and email alice@clinic.org",
        details={"phone": "555-234-5678", "mrn": "MRN-778899"},
    )
    ledger.record_event(
        event_type="EGRESS_POLICY",
        classification=DataClassification.PHI,
        decision="DENIED",
        task_id="t1",
        provider="anthropic",
        reason="Blocked PHI cloud call",
    )

    raw = ledger_path.read_text(encoding="utf-8")
    assert "123-45-6789" not in raw
    assert "alice@clinic.org" not in raw
    assert "555-234-5678" not in raw
    assert "MRN-778899" not in raw

    ok, count, err = ledger.verify_chain_integrity()
    assert ok and count == 2 and err is None

    # Tamper with first record decision
    lines = ledger_path.read_text(encoding="utf-8").splitlines()
    rec0 = json.loads(lines[0])
    rec0["decision"] = "ALLOWED"
    lines[0] = json.dumps(rec0)
    ledger_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    ok2, _, err2 = ledger.verify_chain_integrity()
    assert not ok2 and "record_hash mismatch" in (err2 or "")


# ── 6. DataRetentionController & Hygiene ──────────────────────────────────────
def test_data_retention_controller_wipe_and_backup_hygiene(tmp_path):
    ledger = PHIAuditLedger(tmp_path / "retention.jsonl")
    guard = DataClassificationGuard(audit_ledger=ledger)
    ret = DataRetentionController(
        retention_seconds={
            DataClassification.PUBLIC: 3600.0,
            DataClassification.INTERNAL: 3600.0,
            DataClassification.CONFIDENTIAL: 60.0,
            DataClassification.PHI: 10.0,
        },
        secure_wipe_before_unlink=True,
        audit_ledger=ledger,
        guard=guard,
    )

    scratch_dir = tmp_path / "phi_worktree"
    scratch_dir.mkdir()
    scratch_file = scratch_dir / "payload.txt"
    scratch_file.write_text("patient MRN-112233 test artifact", encoding="utf-8")

    mem_store = {"swe::k1::plan": {"plan": "scrubbed"}}
    t0 = 1_000_000.0
    ret.register_artifact(
        artifact_id="wt::k1",
        classification=DataClassification.PHI,
        kind="worktree",
        path=scratch_dir,
        created_at=t0,
    )
    ret.register_artifact(
        artifact_id="mem::k1",
        classification=DataClassification.PHI,
        kind="shared_memory",
        memory_key="swe::k1::plan",
        created_at=t0,
    )

    # Cannot extend TTL or downgrade on re-registration
    ret.register_artifact(
        artifact_id="wt::k1",
        classification=DataClassification.PUBLIC,
        kind="worktree",
        path=scratch_dir,
        created_at=t0,
    )
    assert ret.list_active()[0].classification == DataClassification.PHI

    # Not yet expired at +5s
    assert ret.purge_expired(now=t0 + 5.0, memory_purge_fn=mem_store.pop) == []
    assert scratch_dir.exists()

    # Expired at +15s: securely wiped and purged from memory
    purged = ret.purge_expired(now=t0 + 15.0, memory_purge_fn=lambda k: mem_store.pop(k, None))
    assert set(purged) == {"wt::k1", "mem::k1"}
    assert not scratch_dir.exists()
    assert "swe::k1::plan" not in mem_store

    # Backup hygiene: reject remote URI and reject unredacted PHI plaintext
    ok_remote, reason_remote = ret.validate_backup_artifact(
        backup_path="s3://my-bucket/phi_backup.jsonl",
        content="sanitized clinical summary",
        classification=DataClassification.PHI,
    )
    assert not ok_remote and "prohibited" in reason_remote.lower()

    ok_raw, reason_raw = ret.validate_backup_artifact(
        backup_path=tmp_path / "local_backup.jsonl",
        content="directive contained SSN 123-45-6789",
        classification=DataClassification.PHI,
    )
    assert not ok_raw and "unredacted phi" in reason_raw.lower()

    scrubbed_content, _ = sanitize_phi_text("directive contained SSN 123-45-6789")
    ok_clean, _ = ret.validate_backup_artifact(
        backup_path=tmp_path / "local_backup.jsonl",
        content=scrubbed_content,
        classification=DataClassification.PHI,
    )
    assert ok_clean

    # Embedding preparation records stage & scrubs PHI
    tracker = LifecycleClassificationTracker(task_id="emb1", guard=guard, audit_ledger=ledger)
    emb_text, emb_cls = ret.prepare_embedding_text("SSN 123-45-6789 summary", tracker, redact_for_index=True)
    assert emb_cls == DataClassification.PHI
    assert "123-45-6789" not in emb_text


# ── 7. ProviderRegistry & OracleAuditor Fail-Closed PHI Tests ─────────────────
def test_provider_registry_and_oracle_auditor_enforce_phi_boundaries(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANTUMFLEX_CLOUD_EGRESS", "enabled")
    monkeypatch.setenv("QUANTUMFLEX_DEVELOPER_PROVIDER", "anthropic")
    monkeypatch.setenv("QUANTUMFLEX_DEVELOPER_MODEL", "claude-sonnet-cfg")

    ledger = PHIAuditLedger(tmp_path / "reg_phi.jsonl")
    cloud_client = ScriptedAnthropicClient(lambda _m, _p: _msg("should never run", "claude-sonnet-cfg"))
    cloud_provider = AnthropicProvider(api_key="mock-key-v351", client=cloud_client, retry_policy=FAST_RETRY, sleep=_no_sleep)
    local_router = FakeMeshRouter(lambda _a, _m, _p: f"```python\n{VALID_CACHE_CODE}\n```")

    registry = ProviderRegistry(
        role_configs=load_role_configs(),
        providers={"anthropic": cloud_provider, "ollama": OllamaProvider(router=local_router)},
        phi_audit_ledger=ledger,
    )

    with pytest.raises(CloudEgressViolationError):
        run(
            registry.generate_for_role(
                ProviderRole.DEVELOPER,
                prompt="Implement parser for patient SSN 123-45-6789",
                task_id="phi-egress-stop",
            )
        )
    # Cloud provider must never have been contacted (0 egress, no cloud fallback)
    assert len(cloud_client.calls) == 0

    # Local-only registry with Pixel node override must fail LocalModelPolicy on PHI
    pixel_router = FakeMeshRouter(lambda _a, _m, _p: "ok", node_override="qfx-pixel")
    pixel_reg = ProviderRegistry(
        providers={"ollama": OllamaProvider(router=pixel_router)},
        phi_audit_ledger=ledger,
    )
    with pytest.raises(LocalPolicyViolationError):
        run(
            pixel_reg.generate_for_role(
                ProviderRole.ARCHITECT,
                prompt="Plan parser for patient MRN-554433",
                task_id="pixel-phi-block",
            )
        )


# ── 8. AutonomousSWEPipeline End-to-End Integration ───────────────────────────
def test_pipeline_aborts_fail_closed_when_cloud_configured_for_phi(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANTUMFLEX_CLOUD_EGRESS", "enabled")
    monkeypatch.setenv("QUANTUMFLEX_DEVELOPER_PROVIDER", "anthropic")
    monkeypatch.setenv("QUANTUMFLEX_DEVELOPER_MODEL", "claude-sonnet-cfg")

    ledger = PHIAuditLedger(tmp_path / "pipe_abort_phi.jsonl")
    cloud_client = ScriptedAnthropicClient(lambda _m, _p: _msg(f"```python\n{VALID_CACHE_CODE}\n```", "claude-sonnet-cfg"))
    cloud_provider = AnthropicProvider(api_key="mock-key-v351", client=cloud_client, retry_policy=FAST_RETRY, sleep=_no_sleep)
    local_router = FakeMeshRouter(lambda _a, _m, _p: "- Plan LRUCache cleanly")

    registry = ProviderRegistry(
        role_configs=load_role_configs(),
        providers={"anthropic": cloud_provider, "ollama": OllamaProvider(router=local_router)},
        phi_audit_ledger=ledger,
    )
    repo = _init_temp_git_repo(tmp_path)
    oracle = ReferenceOracle(reference_dir=_copy_ref_dir(tmp_path))
    pipe = AutonomousSWEPipeline(
        router=local_router,
        tx_manager=WorktreeTransactionManager(workspace_root=repo),
        verifier=AutonomousVerifier(),
        memory=SharedWorkingMemory(ledger_path=tmp_path / "abort_mem.jsonl"),
        reference_oracle_inst=oracle,
        provider_registry=registry,
        audit_log=tmp_path / "abort_audit.jsonl",
        workspace_root=repo,
    )

    directive = "Implement `LRUCache` in `lru_cache.py` indexing patient SSN 123-45-6789 and MRN-998877"
    report = run(
        pipe.execute_task(
            task_id="phi_cloud_abort",
            directive=directive,
            target_file_rel="benchmarks/reference_implementations/lru_cache.py",
            test_file_rel="tests/test_lru_phi_abort.py",
            test_command=[sys.executable, "-m", "pytest", "tests/test_lru_phi_abort.py"],
        )
    )

    assert len(cloud_client.calls) == 0
    assert not report.tests_passed
    assert not report.verification_verdict.verified
    assert report.commit_hash is None
    assert report.data_classification == "PHI"
    contract = report.to_verification_contract()
    assert contract["data_classification"] == "PHI"
    assert contract["cloud_egress_permitted"] is False
    assert "123-45-6789" not in report.directive
    assert "MRN-998877" not in report.directive
    assert "123-45-6789" not in report.verification_verdict.summary


def test_pipeline_local_first_phi_succeeds_with_redacted_storage_and_purge(tmp_path, monkeypatch):
    # Ensure all-local routing even without cloud keys
    for k in ("QUANTUMFLEX_CLOUD_EGRESS", "ANTHROPIC_API_KEY", "QUANTUMFLEX_DEVELOPER_PROVIDER"):
        monkeypatch.delenv(k, raising=False)

    ledger = PHIAuditLedger(tmp_path / "pipe_local_phi.jsonl")
    guard = DataClassificationGuard(audit_ledger=ledger)
    ret = DataRetentionController(purge_phi_scratch_on_completion=True, audit_ledger=ledger, guard=guard)

    call_counts = {"dev": 0}

    def responder(_agent_id: str, _model: str, prompt: str) -> str:
        if "Architectural Plan" in prompt:
            return "- Store patient index records in OrderedDict with capacity bound."
        if "QA automation engineer" in prompt:
            return f"```python\n{VALID_CACHE_TEST}\n```"
        call_counts["dev"] += 1
        if call_counts["dev"] == 1:
            # First attempt intentionally triggers a rework traceback cycle echoing PHI
            return f"```python\n{DEFECTIVE_CACHE_CODE}\n```"
        return f"```python\n{VALID_CACHE_CODE}\n```"

    router = FakeMeshRouter(responder, node_override="qfx-yoga")
    registry = ProviderRegistry(
        providers={"ollama": OllamaProvider(router=router)},
        phi_audit_ledger=ledger,
        classification_guard=guard,
    )
    repo = _init_temp_git_repo(tmp_path)
    tx = WorktreeTransactionManager(workspace_root=repo)
    oracle = ReferenceOracle(reference_dir=_copy_ref_dir(tmp_path))
    mem = SharedWorkingMemory(ledger_path=tmp_path / "local_mem.jsonl")
    audit_path = tmp_path / "local_audit.jsonl"

    pipe = AutonomousSWEPipeline(
        router=router,
        tx_manager=tx,
        verifier=AutonomousVerifier(),
        memory=mem,
        reference_oracle_inst=oracle,
        provider_registry=registry,
        audit_log=audit_path,
        workspace_root=repo,
        phi_ledger=ledger,
        data_guard=guard,
        retention_controller=ret,
    )

    directive = (
        "Implement `LRUCache(capacity: int)` in `lru_cache.py` (`get`, `put`, `size`, `clear`) "
        "for patient intake SSN 123-45-6789 contact clinician@hospital.org"
    )
    report = run(
        pipe.execute_task(
            task_id="phi_local_pass",
            directive=directive,
            target_file_rel="benchmarks/reference_implementations/lru_cache.py",
            test_file_rel="tests/test_lru_phi_local.py",
            test_command=[sys.executable, "-m", "pytest", "tests/test_lru_phi_local.py"],
            max_rework_attempts=2,
        )
    )

    assert report.fully_certified
    assert report.tests_passed
    assert report.rework_attempts == 1
    assert report.data_classification == "PHI"
    assert report.phi_redactions_applied > 0

    contract = report.to_verification_contract()
    assert contract["data_classification"] == "PHI"
    assert contract["cloud_egress_permitted"] is False
    assert contract["architect_provider"] == "ollama"
    assert contract["developer_provider"] == "ollama"
    assert contract["verification_provider"] == "local"

    # Zero raw PHI persisted anywhere on disk or in rework tracebacks
    for disk_file in (audit_path, tmp_path / "local_mem.jsonl", tmp_path / "pipe_local_phi.jsonl"):
        text = disk_file.read_text(encoding="utf-8")
        assert "123-45-6789" not in text
        assert "clinician@hospital.org" not in text

    for rw in report.rework_history:
        assert "123-45-6789" not in rw.rework_prompt
        assert "clinician@hospital.org" not in rw.rework_prompt

    # Scratch worktree and shared memory key purged on completion
    assert not Path(report.worktree_path).exists()
    assert mem.get("swe::phi_local_pass::plan") is None

    # Ledger hash chain intact
    ok, count, err = ledger.verify_chain_integrity()
    assert ok and count >= 4 and err is None


def test_oracle_auditor_redacts_phi_fields_and_escalates_from_test_fixture(tmp_path):
    ledger = PHIAuditLedger(tmp_path / "oracle_phi.jsonl")
    guard = DataClassificationGuard(audit_ledger=ledger)
    tracker = LifecycleClassificationTracker(task_id="oa-phi", guard=guard, audit_ledger=ledger)

    # Auditor sees INVALID_TEST verdict and echoes raw SSN/MRN in its JSON fields
    router = FakeMeshRouter(
        lambda _a, _m, _p: json.dumps(
            {
                "verdict": "INVALID_TEST",
                "confidence": 0.9,
                "reasoning": "Test mismatched reference for patient SSN 123-45-6789",
                "remediation_hint": "Fix expectation for MRN-991122",
            }
        ),
        node_override="qfx-yoga",
    )
    registry = ProviderRegistry(
        providers={"ollama": OllamaProvider(router=router)},
        phi_audit_ledger=ledger,
        classification_guard=guard,
    )
    oracle = ReferenceOracle(reference_dir=_copy_ref_dir(tmp_path))
    auditor = OracleAuditor(provider_registry=registry, reference_oracle_inst=oracle)

    phi_bad_test = """
def test_lru_phi_wrong():
    # patient SSN 123-45-6789 intake test
    c = LRUCache(2)
    c.put("a", 1)
    assert c.get("a") == 999
""".strip()

    res = run(
        auditor.audit(
            directive="Implement `LRUCache` in `lru_cache.py`",
            test_code=phi_bad_test,
            module_name="lru_cache",
            target_component_name="LRUCache",
            task_id="oa-phi",
            classification_context=tracker,
        )
    )

    assert res.verdict == OracleVerdict.INVALID_TEST
    assert tracker.classification == DataClassification.PHI
    assert "123-45-6789" not in res.summary
    assert "123-45-6789" not in res.reasoning
    assert "MRN-991122" not in res.remediation_hint


def test_pipeline_mid_lifecycle_phi_escalation_blocks_subsequent_cloud_role(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANTUMFLEX_CLOUD_EGRESS", "enabled")
    # Architect is local Ollama (runs first); Developer is cloud Anthropic (runs after Architect)
    monkeypatch.setenv("QUANTUMFLEX_ARCHITECT_PROVIDER", "ollama")
    monkeypatch.setenv("QUANTUMFLEX_ARCHITECT_LOCAL_MODEL", "athena:latest")
    monkeypatch.setenv("QUANTUMFLEX_DEVELOPER_PROVIDER", "anthropic")
    monkeypatch.setenv("QUANTUMFLEX_DEVELOPER_MODEL", "claude-sonnet-cfg")

    ledger = PHIAuditLedger(tmp_path / "mid_esc.jsonl")
    cloud_client = ScriptedAnthropicClient(lambda _m, _p: _msg(f"```python\n{VALID_CACHE_CODE}\n```", "claude-sonnet-cfg"))
    cloud_provider = AnthropicProvider(api_key="mock-key-v351", client=cloud_client, retry_policy=FAST_RETRY, sleep=_no_sleep)
    # Local Architect injects PHI retrieved from RAG context into an otherwise PUBLIC task
    local_router = FakeMeshRouter(
        lambda _a, _m, _p: "- Plan cache handling clinical patient SSN 987-65-4321 safely",
        node_override="qfx-yoga",
    )

    registry = ProviderRegistry(
        role_configs=load_role_configs(),
        providers={"anthropic": cloud_provider, "ollama": OllamaProvider(router=local_router)},
        phi_audit_ledger=ledger,
    )
    repo = _init_temp_git_repo(tmp_path)
    oracle = ReferenceOracle(reference_dir=_copy_ref_dir(tmp_path))
    pipe = AutonomousSWEPipeline(
        router=local_router,
        tx_manager=WorktreeTransactionManager(workspace_root=repo),
        verifier=AutonomousVerifier(),
        memory=SharedWorkingMemory(ledger_path=tmp_path / "mid_mem.jsonl"),
        reference_oracle_inst=oracle,
        provider_registry=registry,
        audit_log=tmp_path / "mid_audit.jsonl",
        workspace_root=repo,
    )

    # Directive starts strictly PUBLIC
    report = run(
        pipe.execute_task(
            task_id="mid_esc_task",
            directive="Implement `LRUCache` in `lru_cache.py`",
            target_file_rel="benchmarks/reference_implementations/lru_cache.py",
            test_file_rel="tests/test_lru_mid_esc.py",
            test_command=[sys.executable, "-m", "pytest", "tests/test_lru_mid_esc.py"],
        )
    )

    # Escalation occurred at Architect/Athena stage, so Developer cloud call must abort fail-closed
    assert len(cloud_client.calls) == 0
    assert not report.tests_passed
    assert report.data_classification == "PHI"
    assert report.to_verification_contract()["cloud_egress_permitted"] is False
    mem_text = (tmp_path / "mid_mem.jsonl").read_text(encoding="utf-8")
    assert "987-65-4321" not in mem_text

