# tests/test_v3_5_stage3_4_integration.py
"""
QuantumFlex v3.5 — Stage 3 & Stage 4 Integration Test Suite (Mocked; No Cloud Spend)
====================================================================================
Mandatory verification gates before live Claude integration:
  1. Provider switching across roles via ProviderRegistry -> AutonomousSWEPipeline.
  2. Cloud unavailable -> Ollama local fallback (preserving Athena routing).
  3. WAN disconnected at socket layer -> full local pipeline execution.
  4. Oracle disagreement classification (VALID, INVALID_TEST, AMBIGUOUS_SPEC, REFERENCE_ERROR).
  5. Ambiguous specification handling & fail-closed abort.
  6. Reference implementation corruption detection (hash mismatch, AST syntax error, missing symbol).
  7. OracleAuditor safeguards: never override AST Guard, never approve own tests,
     never see QA reasoning, never mutate reference or hidden files.
  8. Verification contract record accuracy & zero primary workspace contamination.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
import socket
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional

import anthropic
import httpx
import pytest

from mcp_layer.ast_guard import ASTGuard, ASTValidationResult, ASTViolationType
from mcp_layer.autonomous_swe_pipeline import AutonomousSWEPipeline
from mcp_layer.autonomous_verifier import AutonomousVerifier
from mcp_layer.dispatcher import WorkloadPriority
from mcp_layer.execution.transaction_manager import WorktreeTransactionManager
from mcp_layer.mesh_router import InferenceResult
from mcp_layer.providers import (
    GenerationResult,
    OracleAuditResult,
    OracleAuditor,
    OracleVerdict,
    ProviderConfigError,
    ProviderHealth,
    ProviderRegistry,
    ProviderRole,
    RetryPolicy,
    load_role_configs,
)
from mcp_layer.providers.anthropic_provider import AnthropicProvider
from mcp_layer.providers.ollama_provider import OllamaProvider
from mcp_layer.reference_oracle import ReferenceOracle
from mcp_layer.shared_working_memory import SharedWorkingMemory

FAST_RETRY = RetryPolicy(max_attempts=2, base_delay_sec=0.0, max_delay_sec=0.0, jitter=0.0)
_REQ = httpx.Request("POST", "https://api.anthropic.com/v1/messages")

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

BAD_CACHE_TEST = """
def test_lru_wrong_expectation():
    c = LRUCache(2)
    c.put("a", 10)
    assert c.get("a") == 999
""".strip()

LRU_DIRECTIVE = (
    "Implement `LRUCache(capacity: int)` in `lru_cache.py` with "
    "`get(key)`, `put(key, value)`, `size() -> int`, `clear() -> None`."
)


def run(coro):
    return asyncio.run(coro)


async def _no_sleep(_s: float) -> None:
    return None


def _msg(text: str, model: str) -> Any:
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=text)],
        model=model,
        stop_reason="end_turn",
        usage=SimpleNamespace(input_tokens=80, output_tokens=30),
    )


class ScriptedAnthropicClient:
    """Fake AsyncAnthropic client whose responses depend on requested model or prompt."""

    def __init__(self, responder: Callable[[str, str], Any]) -> None:
        self._responder = responder
        self.calls: List[Dict[str, Any]] = []
        self.messages = self

    async def create(self, *, model, max_tokens, messages, system=None, timeout=None):  # noqa: ANN001
        prompt = messages[0]["content"]
        self.calls.append({"model": model, "prompt": prompt, "system": system})
        item = self._responder(model, prompt)
        if isinstance(item, BaseException):
            raise item
        return item


class FakeMeshRouter:
    """In-memory MeshRouter substitute preserving Athena/Qwen/Amara dispatch signatures."""

    def __init__(self, responder: Callable[[str, str, str], str]) -> None:
        self._responder = responder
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
        node = "qfx-yoga" if priority in (WorkloadPriority.ATHENA_RAG, WorkloadPriority.AGENT_EXECUTION) else "g6pro"
        return InferenceResult(
            status="OK",
            target_node=node,
            model=model,
            response_text=text,
            latency_ms=5.0,
            tokens_evaluated=20,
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


def _copy_ref_dir(tmp_path: Path, modules: List[str] = ("lru_cache",)) -> Path:
    src_ref = Path("/home/quant/mycelium/benchmarks/reference_implementations")
    dst_ref = tmp_path / "refs"
    dst_ref.mkdir(parents=True, exist_ok=True)
    for mod in modules:
        shutil.copy2(src_ref / f"{mod}.py", dst_ref / f"{mod}.py")
    return dst_ref


def _make_pipeline(
    tmp_path: Path,
    *,
    registry: ProviderRegistry,
    router: Any = None,
    ref_dir: Optional[Path] = None,
    expected_hashes: Optional[Dict[str, str]] = None,
) -> tuple[AutonomousSWEPipeline, Path]:
    repo = _init_temp_git_repo(tmp_path)
    tx = WorktreeTransactionManager(workspace_root=repo)
    oracle = ReferenceOracle(reference_dir=ref_dir or _copy_ref_dir(tmp_path))
    auditor = OracleAuditor(
        provider_registry=registry,
        reference_oracle_inst=oracle,
        expected_reference_hashes=expected_hashes,
    )
    pipe = AutonomousSWEPipeline(
        router=router or FakeMeshRouter(lambda _a, _m, _p: "pass"),
        tx_manager=tx,
        verifier=AutonomousVerifier(),
        memory=SharedWorkingMemory(ledger_path=tmp_path / "mem.jsonl"),
        reference_oracle_inst=oracle,
        provider_registry=registry,
        oracle_auditor=auditor,
        audit_log=tmp_path / "swe_audit.jsonl",
        workspace_root=repo,
    )
    return pipe, repo


def _hybrid_env(**overrides: str) -> Dict[str, str]:
    env = {
        "QUANTUMFLEX_ARCHITECT_PROVIDER": "anthropic",
        "QUANTUMFLEX_ARCHITECT_MODEL": "claude-opus-cfg",
        "QUANTUMFLEX_DEVELOPER_PROVIDER": "anthropic",
        "QUANTUMFLEX_DEVELOPER_MODEL": "claude-sonnet-cfg",
        "QUANTUMFLEX_QA_PROVIDER": "anthropic",
        "QUANTUMFLEX_QA_MODEL": "claude-sonnet-cfg",
        "QUANTUMFLEX_ORACLE_AUDITOR_PROVIDER": "ollama",
        "QUANTUMFLEX_ORACLE_AUDITOR_LOCAL_MODEL": "amara:latest",
        "QUANTUMFLEX_VERIFICATION_PROVIDER": "ollama",
        "QUANTUMFLEX_VERIFICATION_LOCAL_MODEL": "amara:latest",
    }
    env.update(overrides)
    return env


# ── 1. Provider switching & Verification Contract ─────────────────────────────
def test_stage3_provider_switching_hybrid_and_verification_contract(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANTUMFLEX_CLOUD_EGRESS", "enabled")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-key")

    def claude_resp(model: str, prompt: str):
        if model == "claude-opus-cfg":
            return _msg("- LRUCache plan", model)
        if "QA automation engineer" in prompt:
            return _msg(f"```python\n{VALID_CACHE_TEST}\n```", model)
        return _msg(f"```python\n{VALID_CACHE_CODE}\n```", model)

    fake_router = FakeMeshRouter(
        lambda _aid, _m, _p: json.dumps({"verdict": "VALID", "summary": "Matches LRUCache spec."})
    )
    reg = ProviderRegistry(
        role_configs=load_role_configs(_hybrid_env()),
        providers={
            "anthropic": AnthropicProvider(client=ScriptedAnthropicClient(claude_resp), retry_policy=FAST_RETRY, sleep=_no_sleep),
            "ollama": OllamaProvider(router=fake_router, retry_policy=FAST_RETRY, sleep=_no_sleep),
        },
    )
    pipe, repo = _make_pipeline(tmp_path, registry=reg, router=fake_router)

    report = run(
        pipe.execute_task(
            task_id="v35-hybrid-01",
            directive=LRU_DIRECTIVE,
            target_file_rel="src/lru_cache.py",
            test_file_rel="tests/test_lru_cache.py",
            component_name="LRUCache",
        )
    )

    assert report.fully_certified is True
    assert report.commit_hash is not None
    assert report.ast_guarded is True
    assert report.oracle_prevalidated is True
    assert report.oracle_verdict == "VALID"

    contract = report.to_verification_contract(hidden_tests_passed=True, workspace_clean=True)
    assert contract["architect_provider"] == "anthropic"
    assert contract["developer_provider"] == "anthropic"
    assert contract["qa_provider"] == "anthropic"
    assert contract["oracle_auditor_provider"] == "ollama"
    assert contract["verification_provider"] == "local"
    assert contract["oracle_verdict"] == "VALID"
    assert contract["ast_guard_passed"] is True
    assert contract["public_tests_passed"] is True
    assert contract["hidden_tests_passed"] is True
    assert contract["commit_created"] is True
    assert contract["models"]["architect"] == "claude-opus-cfg"
    assert contract["models"]["developer"] == "claude-sonnet-cfg"
    assert contract["models"]["verification"] == "amara:latest"

    # Confirm Athena/Amara verification remained local via OllamaProvider
    assert fake_router.calls[0]["priority"] == WorkloadPriority.AGENT_EXECUTION  # amara:latest on Yoga
    # Confirm zero dirty files in temp primary repo
    assert subprocess.check_output(["git", "status", "--porcelain"], cwd=repo, text=True).strip() == ""


def test_stage3_all_local_switching_preserves_athena_rag_priority(tmp_path, monkeypatch):
    monkeypatch.delenv("QUANTUMFLEX_CLOUD_EGRESS", raising=False)

    def local_resp(agent_id: str, model: str, prompt: str) -> str:
        if "athena_planner" in agent_id:
            return "- LRUCache plan"
        if "oracle_auditor" in agent_id:
            return json.dumps({"verdict": "VALID", "summary": "OK"})
        if "qwen_test" in agent_id:
            return f"```python\n{VALID_CACHE_TEST}\n```"
        return f"```python\n{VALID_CACHE_CODE}\n```"

    fake_router = FakeMeshRouter(local_resp)
    reg = ProviderRegistry(
        role_configs=load_role_configs({}),  # default all-local
        providers={"ollama": OllamaProvider(router=fake_router, retry_policy=FAST_RETRY, sleep=_no_sleep)},
    )
    pipe, _ = _make_pipeline(tmp_path, registry=reg, router=fake_router)
    report = run(
        pipe.execute_task(
            task_id="v35-local-01",
            directive=LRU_DIRECTIVE,
            target_file_rel="src/lru_cache.py",
            test_file_rel="tests/test_lru_cache.py",
            component_name="LRUCache",
        )
    )

    assert report.fully_certified is True
    # Architect used Athena -> ATHENA_RAG preserved!
    assert fake_router.calls[0]["model"] == "athena:latest"
    assert fake_router.calls[0]["priority"] == WorkloadPriority.ATHENA_RAG
    assert report.to_verification_contract()["architect_provider"] == "ollama"
    assert report.to_verification_contract()["developer_provider"] == "ollama"


# ── 2. Claude unavailable -> Ollama local fallback ────────────────────────────
def test_stage3_claude_unavailable_falls_back_to_ollama_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANTUMFLEX_CLOUD_EGRESS", "enabled")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-key")

    def failing_claude(model: str, prompt: str):
        raise anthropic.APIConnectionError(request=_REQ)

    def local_resp(agent_id: str, model: str, prompt: str) -> str:
        if "athena_planner" in agent_id:
            return "- Local Athena plan"
        if "oracle_auditor" in agent_id:
            return json.dumps({"verdict": "VALID", "summary": "Passed local audit"})
        if "qwen_test" in agent_id:
            return f"```python\n{VALID_CACHE_TEST}\n```"
        return f"```python\n{VALID_CACHE_CODE}\n```"

    fake_router = FakeMeshRouter(local_resp)
    reg = ProviderRegistry(
        role_configs=load_role_configs(_hybrid_env()),
        providers={
            "anthropic": AnthropicProvider(client=ScriptedAnthropicClient(failing_claude), retry_policy=FAST_RETRY, sleep=_no_sleep),
            "ollama": OllamaProvider(router=fake_router, retry_policy=FAST_RETRY, sleep=_no_sleep),
        },
    )
    pipe, _ = _make_pipeline(tmp_path, registry=reg, router=fake_router)

    report = run(
        pipe.execute_task(
            task_id="v35-fallback-01",
            directive=LRU_DIRECTIVE,
            target_file_rel="src/lru_cache.py",
            test_file_rel="tests/test_lru_cache.py",
            component_name="LRUCache",
        )
    )

    assert report.fully_certified is True
    assert report.commit_hash is not None
    contract = report.to_verification_contract()
    assert contract["architect_provider"] == "ollama"
    assert contract["developer_provider"] == "ollama"
    assert contract["qa_provider"] == "ollama"
    assert contract["models"]["architect"] == "athena:latest"
    assert contract["models"]["developer"] == "qwen2.5-coder:7b"
    assert len(contract["fallbacks_used"]) == 3


# ── 3. WAN disconnected -> pipeline still operates locally ────────────────────
def test_stage3_wan_disconnected_pipeline_operates_locally(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANTUMFLEX_CLOUD_EGRESS", "enabled")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-key")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://203.0.113.10")

    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    blocked: List[Any] = []

    def _loopback(addr: Any) -> bool:
        h = str(addr[0]) if isinstance(addr, tuple) else str(addr)
        return h in ("127.0.0.1", "::1", "localhost") or h.startswith("/")

    def deny_wan_connect(self, addr):  # noqa: ANN001
        if self.family == socket.AF_UNIX or _loopback(addr):
            return real_connect(self, addr)
        blocked.append(addr)
        raise PermissionError(f"QFSOV WAN blocked: {addr}")

    def deny_wan_connect_ex(self, addr):  # noqa: ANN001
        if self.family == socket.AF_UNIX or _loopback(addr):
            return real_connect_ex(self, addr)
        blocked.append(addr)
        return 13

    monkeypatch.setattr(socket.socket, "connect", deny_wan_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", deny_wan_connect_ex)

    def local_resp(agent_id: str, model: str, prompt: str) -> str:
        if "athena_planner" in agent_id:
            return "- Offline Athena plan"
        if "oracle_auditor" in agent_id:
            return json.dumps({"verdict": "VALID", "summary": "OK offline"})
        if "qwen_test" in agent_id:
            return f"```python\n{VALID_CACHE_TEST}\n```"
        return f"```python\n{VALID_CACHE_CODE}\n```"

    reg = ProviderRegistry(
        role_configs=load_role_configs(_hybrid_env()),
        providers={
            # Real AnthropicProvider & AsyncAnthropic SDK — proves socket layer stops WAN
            "anthropic": AnthropicProvider(retry_policy=FAST_RETRY, sleep=_no_sleep, timeout_sec=3.0),
            "ollama": OllamaProvider(router=FakeMeshRouter(local_resp), retry_policy=FAST_RETRY, sleep=_no_sleep),
        },
    )
    pipe, _ = _make_pipeline(tmp_path, registry=reg)
    report = run(
        pipe.execute_task(
            task_id="v35-zero-wan-01",
            directive=LRU_DIRECTIVE,
            target_file_rel="src/lru_cache.py",
            test_file_rel="tests/test_lru_cache.py",
            component_name="LRUCache",
        )
    )

    assert blocked, "Expected real Anthropic SDK call to hit socket-layer WAN block"
    assert report.fully_certified is True
    assert report.commit_hash is not None
    assert all(
        report.provider_telemetry[f"{r}_provider"] == "ollama"
        for r in ("architect", "developer", "qa", "oracle_auditor")
    )


# ── 4 & 5. OracleAuditor verdicts: disagreement, ambiguous spec, fail-closed ──
def test_stage4_oracle_disagreement_and_auditor_cannot_override_failed_reference(tmp_path):
    ref_dir = _copy_ref_dir(tmp_path)
    seen_prompts: List[str] = []

    def aud_resp(_aid, _m, prompt: str) -> str:
        seen_prompts.append(prompt)
        # Adversarial / confused auditor tries to say VALID even though reference execution FAILED!
        return json.dumps({"verdict": "VALID", "summary": "Looks okay to me"})

    reg = ProviderRegistry(
        role_configs=load_role_configs({}),
        providers={"ollama": OllamaProvider(router=FakeMeshRouter(aud_resp), retry_policy=FAST_RETRY, sleep=_no_sleep)},
    )
    auditor = OracleAuditor(provider_registry=reg, reference_oracle_inst=ReferenceOracle(reference_dir=ref_dir))

    res = run(
        auditor.audit(
            directive=LRU_DIRECTIVE,
            test_code=BAD_CACHE_TEST,
            module_name="lru_cache",
            target_component_name="LRUCache",
            qa_provider="anthropic",
            qa_model="claude-sonnet-cfg",
        )
    )
    # Must NEVER return VALID when ReferenceOracle failed
    assert res.verdict == OracleVerdict.INVALID_TEST
    assert res.reference_passed is False
    assert res.oracle_disagreement is True
    assert "fail-closed" in res.summary.lower()
    # Prompt isolation: contains directive, reference implementation, tests, and execution failure
    assert LRU_DIRECTIVE in seen_prompts[0]
    assert "class LRUCache" in seen_prompts[0]
    assert "test_lru_wrong_expectation" in seen_prompts[0]
    assert "999" in seen_prompts[0]


def test_stage4_ambiguous_spec_classification_aborts_pipeline_cleanly(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANTUMFLEX_CLOUD_EGRESS", "enabled")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-key")

    def claude_resp(model: str, prompt: str):
        if model == "claude-opus-cfg":
            return _msg("- Plan", model)
        if "QA automation engineer" in prompt:
            return _msg(f"```python\n{BAD_CACHE_TEST}\n```", model)
        return _msg(f"```python\n{VALID_CACHE_CODE}\n```", model)

    fake_router = FakeMeshRouter(
        lambda _aid, _m, _p: json.dumps({
            "verdict": "AMBIGUOUS_SPEC",
            "summary": "Directive did not specify expected value for unknown/edge behavior.",
            "reasoning": "Spec underdetermined.",
        })
    )
    reg = ProviderRegistry(
        role_configs=load_role_configs(_hybrid_env()),
        providers={
            "anthropic": AnthropicProvider(client=ScriptedAnthropicClient(claude_resp), retry_policy=FAST_RETRY, sleep=_no_sleep),
            "ollama": OllamaProvider(router=fake_router, retry_policy=FAST_RETRY, sleep=_no_sleep),
        },
    )
    pipe, _ = _make_pipeline(tmp_path, registry=reg, router=fake_router)
    report = run(
        pipe.execute_task(
            task_id="v35-ambig-01",
            directive=LRU_DIRECTIVE,
            target_file_rel="src/lru_cache.py",
            test_file_rel="tests/test_lru_cache.py",
            component_name="LRUCache",
        )
    )

    assert report.fully_certified is False
    assert report.commit_hash is None
    assert report.oracle_prevalidated is False
    assert report.oracle_verdict == "AMBIGUOUS_SPEC"
    assert report.to_verification_contract()["oracle_disagreement"] is True


def test_stage4_qa_oracle_repair_loop_recovers_invalid_test(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANTUMFLEX_CLOUD_EGRESS", "enabled")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-key")
    qa_attempt = {"n": 0}

    def claude_resp(model: str, prompt: str):
        if model == "claude-opus-cfg":
            return _msg("- Plan", model)
        if "QA automation engineer" in prompt:
            qa_attempt["n"] += 1
            code = BAD_CACHE_TEST if qa_attempt["n"] == 1 else VALID_CACHE_TEST
            return _msg(f"```python\n{code}\n```", model)
        return _msg(f"```python\n{VALID_CACHE_CODE}\n```", model)

    def local_aud(_aid, _m, prompt: str) -> str:
        if "Reference Execution Outcome: PASSED" in prompt:
            return json.dumps({"verdict": "VALID", "summary": "Repaired test passes cleanly."})
        return json.dumps({"verdict": "INVALID_TEST", "summary": "Expected 999 contradicts spec.", "remediation_hint": "Expect 10."})

    reg = ProviderRegistry(
        role_configs=load_role_configs(_hybrid_env()),
        providers={
            "anthropic": AnthropicProvider(client=ScriptedAnthropicClient(claude_resp), retry_policy=FAST_RETRY, sleep=_no_sleep),
            "ollama": OllamaProvider(router=FakeMeshRouter(local_aud), retry_policy=FAST_RETRY, sleep=_no_sleep),
        },
    )
    pipe, _ = _make_pipeline(tmp_path, registry=reg)
    report = run(
        pipe.execute_task(
            task_id="v35-qa-repair-01",
            directive=LRU_DIRECTIVE,
            target_file_rel="src/lru_cache.py",
            test_file_rel="tests/test_lru_cache.py",
            component_name="LRUCache",
        )
    )
    assert qa_attempt["n"] == 2
    assert report.fully_certified is True
    assert report.oracle_verdict == "VALID"
    assert report.commit_hash is not None


# ── 6. Reference implementation corruption detection & immutability ───────────
def test_stage4_detects_reference_corruption_modes_and_preserves_immutability(tmp_path):
    reg = ProviderRegistry(
        role_configs=load_role_configs({}),
        providers={"ollama": OllamaProvider(router=FakeMeshRouter(lambda *_: '{"verdict": "VALID"}'), retry_policy=FAST_RETRY, sleep=_no_sleep)},
    )

    # Mode A: Hash mismatch (corrupted / tampered file)
    ref_dir = _copy_ref_dir(tmp_path)
    auditor_hash = OracleAuditor(
        provider_registry=reg,
        reference_oracle_inst=ReferenceOracle(reference_dir=ref_dir),
        expected_reference_hashes={"lru_cache": "0" * 64},
    )
    res_hash = run(
        auditor_hash.audit(
            directive=LRU_DIRECTIVE,
            test_code=VALID_CACHE_TEST,
            module_name="lru_cache",
            target_component_name="LRUCache",
        )
    )
    assert res_hash.verdict == OracleVerdict.REFERENCE_ERROR
    assert "SHA-256 mismatch" in res_hash.summary

    # Mode B: Syntax error in reference file
    bad_syntax_dir = tmp_path / "refs_syntax"
    bad_syntax_dir.mkdir()
    (bad_syntax_dir / "lru_cache.py").write_text("class LRUCache:\n    def get(self,:\n", encoding="utf-8")
    auditor_syn = OracleAuditor(provider_registry=reg, reference_oracle_inst=ReferenceOracle(reference_dir=bad_syntax_dir))
    res_syn = run(
        auditor_syn.audit(
            directive=LRU_DIRECTIVE,
            test_code=VALID_CACHE_TEST,
            module_name="lru_cache",
            target_component_name="LRUCache",
        )
    )
    assert res_syn.verdict == OracleVerdict.REFERENCE_ERROR
    assert "SyntaxError" in res_syn.summary

    # Mode C: Missing target symbol in reference file
    missing_sym_dir = tmp_path / "refs_missing_sym"
    missing_sym_dir.mkdir()
    (missing_sym_dir / "lru_cache.py").write_text("class OtherThing:\n    pass\n", encoding="utf-8")
    auditor_sym = OracleAuditor(provider_registry=reg, reference_oracle_inst=ReferenceOracle(reference_dir=missing_sym_dir))
    res_sym = run(
        auditor_sym.audit(
            directive=LRU_DIRECTIVE,
            test_code=VALID_CACHE_TEST,
            module_name="lru_cache",
            target_component_name="LRUCache",
        )
    )
    assert res_sym.verdict == OracleVerdict.REFERENCE_ERROR
    assert "LRUCache" in res_sym.summary

    # Mode D: Semantic REFERENCE_ERROR aborts pipeline fail-closed & leaves reference untouched
    ref_file = ref_dir / "lru_cache.py"
    hash_before = hashlib.sha256(ref_file.read_bytes()).hexdigest()
    reg_sem = ProviderRegistry(
        role_configs=load_role_configs({}),
        providers={
            "ollama": OllamaProvider(
                router=FakeMeshRouter(
                    lambda aid, _m, _p: (
                        json.dumps({"verdict": "REFERENCE_ERROR", "summary": "Reference bug"})
                        if "oracle_auditor" in aid
                        else f"```python\n{VALID_CACHE_TEST if 'qwen_test' in aid else VALID_CACHE_CODE}\n```"
                    )
                ),
                retry_policy=FAST_RETRY,
                sleep=_no_sleep,
            )
        },
    )
    pipe, _ = _make_pipeline(tmp_path / "p_ref_err", registry=reg_sem, ref_dir=ref_dir)
    report = run(
        pipe.execute_task(
            task_id="v35-ref-err-01",
            directive=LRU_DIRECTIVE,
            target_file_rel="src/lru_cache.py",
            test_file_rel="tests/test_lru_cache.py",
            component_name="LRUCache",
        )
    )
    assert report.commit_hash is None
    assert report.oracle_verdict == "REFERENCE_ERROR"
    assert hashlib.sha256(ref_file.read_bytes()).hexdigest() == hash_before


# ── 7. Safeguards: never override AST Guard, never approve own tests ──────────
def test_stage4_auditor_never_overrides_ast_guard_and_never_calls_llm(tmp_path):
    ref_dir = _copy_ref_dir(tmp_path)
    llm_calls: List[str] = []

    def tracking_router(aid, _m, _p) -> str:
        llm_calls.append(aid)
        return json.dumps({"verdict": "VALID"})

    reg = ProviderRegistry(
        role_configs=load_role_configs({}),
        providers={"ollama": OllamaProvider(router=FakeMeshRouter(tracking_router), retry_policy=FAST_RETRY, sleep=_no_sleep)},
    )
    auditor = OracleAuditor(provider_registry=reg, reference_oracle_inst=ReferenceOracle(reference_dir=ref_dir))

    # Attempt with redeclared class + forged ast_result=None
    contaminated_test = "class LRUCache:\n    pass\ndef test_fake(): assert True\n"
    res = run(
        auditor.audit(
            directive=LRU_DIRECTIVE,
            test_code=contaminated_test,
            module_name="lru_cache",
            target_component_name="LRUCache",
            ast_result=None,
        )
    )
    assert res.verdict == OracleVerdict.INVALID_TEST
    assert res.ast_guarded is False
    assert llm_calls == []

    # Also attempt with valid-looking test_code but pre-existing failed ASTValidationResult
    failed_ast = ASTValidationResult(
        valid=False, violation_type=ASTViolationType.INVALID_STRUCTURE, reason="Private attribute check"
    )
    res2 = run(
        auditor.audit(
            directive=LRU_DIRECTIVE,
            test_code=VALID_CACHE_TEST,
            module_name="lru_cache",
            target_component_name="LRUCache",
            ast_result=failed_ast,
        )
    )
    assert res2.verdict == OracleVerdict.INVALID_TEST
    assert res2.ast_guarded is False
    assert llm_calls == []


def test_stage4_auditor_refuses_to_approve_its_own_generated_tests(tmp_path):
    ref_dir = _copy_ref_dir(tmp_path)
    # Misconfigured or runtime collision: both QA_GENERATOR and ORACLE_AUDITOR resolve to same model
    env = {
        "QUANTUMFLEX_QA_PROVIDER": "ollama",
        "QUANTUMFLEX_QA_LOCAL_MODEL": "same-model:7b",
        "QUANTUMFLEX_ORACLE_AUDITOR_PROVIDER": "ollama",
        "QUANTUMFLEX_ORACLE_AUDITOR_LOCAL_MODEL": "same-model:7b",
    }
    reg = ProviderRegistry(
        role_configs=load_role_configs(env),
        providers={"ollama": OllamaProvider(router=FakeMeshRouter(lambda *_: '{"verdict": "VALID"}'), retry_policy=FAST_RETRY, sleep=_no_sleep)},
    )
    auditor = OracleAuditor(provider_registry=reg, reference_oracle_inst=ReferenceOracle(reference_dir=ref_dir))

    with pytest.raises(ProviderConfigError, match="independence"):
        run(
            auditor.audit(
                directive=LRU_DIRECTIVE,
                test_code=VALID_CACHE_TEST,
                module_name="lru_cache",
                target_component_name="LRUCache",
            )
        )

    # Also test runtime fallback collision inside pipeline -> aborts fail-closed
    pipe, _ = _make_pipeline(tmp_path / "self_approve", registry=reg, ref_dir=ref_dir)
    report = run(
        pipe.execute_task(
            task_id="v35-self-approve-01",
            directive=LRU_DIRECTIVE,
            target_file_rel="src/lru_cache.py",
            test_file_rel="tests/test_lru_cache.py",
            component_name="LRUCache",
        )
    )
    assert report.fully_certified is False
    assert report.commit_hash is None


def test_stage3_cloud_egress_disabled_by_default_forces_local(tmp_path, monkeypatch):
    """Even when Anthropic roles and key are present, default zero-WAN mode blocks egress and runs locally."""
    monkeypatch.delenv("QUANTUMFLEX_CLOUD_EGRESS", raising=False)
    monkeypatch.delenv("QF_ALLOW_CLOUD_EGRESS", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-key")

    claude_calls: List[str] = []

    def claude_should_never_run(model: str, prompt: str):
        claude_calls.append(model)
        return _msg("unexpected", model)

    def local_resp(agent_id: str, model: str, prompt: str) -> str:
        if "athena_planner" in agent_id:
            return "- Local plan"
        if "oracle_auditor" in agent_id:
            return json.dumps({"verdict": "VALID", "summary": "OK"})
        if "qwen_test" in agent_id:
            return f"```python\n{VALID_CACHE_TEST}\n```"
        return f"```python\n{VALID_CACHE_CODE}\n```"

    reg = ProviderRegistry(
        role_configs=load_role_configs(_hybrid_env()),
        providers={
            "anthropic": AnthropicProvider(client=ScriptedAnthropicClient(claude_should_never_run), retry_policy=FAST_RETRY, sleep=_no_sleep),
            "ollama": OllamaProvider(router=FakeMeshRouter(local_resp), retry_policy=FAST_RETRY, sleep=_no_sleep),
        },
    )
    pipe, repo = _make_pipeline(tmp_path, registry=reg)
    report = run(
        pipe.execute_task(
            task_id="v35-default-nowan-01",
            directive=LRU_DIRECTIVE,
            target_file_rel="src/lru_cache.py",
            test_file_rel="tests/test_lru_cache.py",
            component_name="LRUCache",
        )
    )

    assert claude_calls == []
    assert report.fully_certified is True
    assert report.provider_telemetry["architect_provider"] == "ollama"
    assert report.provider_telemetry["developer_provider"] == "ollama"
    assert report.provider_telemetry["qa_provider"] == "ollama"
    assert len(report.provider_telemetry["fallbacks_used"]) == 3
    assert subprocess.check_output(["git", "status", "--porcelain"], cwd=repo, text=True).strip() == ""
    assert not (Path("/home/quant/mycelium/src/lru_cache.py")).exists()
    assert not (Path("/home/quant/mycelium/tests/test_lru_cache.py")).exists()


# ── 8. Additional Stage 3/4 Failure Modes & Hidden-Test Isolation ─────────────
def test_stage4_auditor_provider_unavailable_fails_closed(tmp_path):
    """When OracleAuditor provider (and fallback) is unavailable, audit MUST fail closed even if reference passes."""
    ref_dir = _copy_ref_dir(tmp_path)
    qa_repair_calls: List[str] = []

    def router_with_dead_auditor(agent_id: str, model: str, prompt: str) -> str:
        if "oracle_auditor" in agent_id:
            raise RuntimeError("auditor node unreachable")
        if "oracle_repair" in agent_id:
            qa_repair_calls.append(agent_id)
        if "athena_planner" in agent_id:
            return "- Plan"
        if "qwen_test" in agent_id:
            return f"```python\n{VALID_CACHE_TEST}\n```"
        return f"```python\n{VALID_CACHE_CODE}\n```"

    reg = ProviderRegistry(
        role_configs=load_role_configs({}),
        providers={"ollama": OllamaProvider(router=FakeMeshRouter(router_with_dead_auditor), retry_policy=FAST_RETRY, sleep=_no_sleep)},
    )
    auditor = OracleAuditor(provider_registry=reg, reference_oracle_inst=ReferenceOracle(reference_dir=ref_dir))
    audit_res = run(
        auditor.audit(
            directive=LRU_DIRECTIVE,
            test_code=VALID_CACHE_TEST,
            module_name="lru_cache",
            target_component_name="LRUCache",
        )
    )
    assert audit_res.reference_passed is True
    assert audit_res.auditor_error is True
    assert audit_res.verdict == OracleVerdict.INVALID_TEST

    pipe, repo = _make_pipeline(tmp_path / "p_dead_aud", registry=reg, ref_dir=ref_dir)
    report = run(
        pipe.execute_task(
            task_id="v35-dead-aud-01",
            directive=LRU_DIRECTIVE,
            target_file_rel="src/lru_cache.py",
            test_file_rel="tests/test_lru_cache.py",
            component_name="LRUCache",
        )
    )
    assert report.fully_certified is False
    assert report.commit_hash is None
    assert report.oracle_prevalidated is False
    assert qa_repair_calls == []
    assert subprocess.check_output(["git", "status", "--porcelain"], cwd=repo, text=True).strip() == ""


def test_stage4_reference_hash_mismatch_aborts_pipeline_cleanly(tmp_path):
    """Reference hash mismatch must abort the entire SWE pipeline before implementation/commit."""
    ref_dir = _copy_ref_dir(tmp_path)
    qa_repair_calls: List[str] = []

    def local_resp(agent_id: str, _m: str, _p: str) -> str:
        if "oracle_repair" in agent_id:
            qa_repair_calls.append(agent_id)
        if "athena_planner" in agent_id:
            return "- Plan"
        if "qwen_test" in agent_id:
            return f"```python\n{VALID_CACHE_TEST}\n```"
        return f"```python\n{VALID_CACHE_CODE}\n```"

    reg = ProviderRegistry(
        role_configs=load_role_configs({}),
        providers={"ollama": OllamaProvider(router=FakeMeshRouter(local_resp), retry_policy=FAST_RETRY, sleep=_no_sleep)},
    )
    pipe, repo = _make_pipeline(
        tmp_path,
        registry=reg,
        ref_dir=ref_dir,
        expected_hashes={"lru_cache": "f" * 64},
    )
    report = run(
        pipe.execute_task(
            task_id="v35-hash-mismatch-01",
            directive=LRU_DIRECTIVE,
            target_file_rel="src/lru_cache.py",
            test_file_rel="tests/test_lru_cache.py",
            component_name="LRUCache",
        )
    )
    assert report.fully_certified is False
    assert report.commit_hash is None
    assert report.oracle_prevalidated is False
    assert report.oracle_verdict == "REFERENCE_ERROR"
    assert qa_repair_calls == []
    assert subprocess.check_output(["git", "status", "--porcelain"], cwd=repo, text=True).strip() == ""


def test_stage3_cloud_api_timeout_triggers_local_fallback(tmp_path, monkeypatch):
    """Cloud APITimeoutError exhausts retry policy then falls back cleanly to local Ollama end-to-end."""
    monkeypatch.setenv("QUANTUMFLEX_CLOUD_EGRESS", "enabled")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-key")
    timeout_calls: List[str] = []

    def timing_out_claude(model: str, _prompt: str):
        timeout_calls.append(model)
        raise anthropic.APITimeoutError(request=_REQ)

    def local_resp(agent_id: str, _m: str, _p: str) -> str:
        if "athena_planner" in agent_id:
            return "- Local timeout recovery plan"
        if "oracle_auditor" in agent_id:
            return json.dumps({"verdict": "VALID", "summary": "Verified locally"})
        if "qwen_test" in agent_id:
            return f"```python\n{VALID_CACHE_TEST}\n```"
        return f"```python\n{VALID_CACHE_CODE}\n```"

    reg = ProviderRegistry(
        role_configs=load_role_configs(_hybrid_env()),
        providers={
            "anthropic": AnthropicProvider(client=ScriptedAnthropicClient(timing_out_claude), retry_policy=FAST_RETRY, sleep=_no_sleep),
            "ollama": OllamaProvider(router=FakeMeshRouter(local_resp), retry_policy=FAST_RETRY, sleep=_no_sleep),
        },
    )
    pipe, _ = _make_pipeline(tmp_path, registry=reg)
    report = run(
        pipe.execute_task(
            task_id="v35-cloud-timeout-01",
            directive=LRU_DIRECTIVE,
            target_file_rel="src/lru_cache.py",
            test_file_rel="tests/test_lru_cache.py",
            component_name="LRUCache",
        )
    )
    # 3 cloud roles * 2 retries = 6 cloud timeout attempts before local fallback
    assert len(timeout_calls) == 6
    assert report.fully_certified is True
    assert report.commit_hash is not None
    assert report.provider_telemetry["developer_provider"] == "ollama"
    assert len(report.provider_telemetry["fallbacks_used"]) == 3
    assert all("ProviderTimeoutError" in fb["reason"] for fb in report.provider_telemetry["fallbacks_used"])


def test_stage3_local_fallback_unavailable_aborts_safely(tmp_path, monkeypatch):
    """When both cloud API and local Ollama fallback are unavailable, pipeline aborts safely with no commit."""
    monkeypatch.setenv("QUANTUMFLEX_CLOUD_EGRESS", "enabled")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-key")

    def failing_claude(_model: str, _prompt: str):
        raise anthropic.APITimeoutError(request=_REQ)

    def failing_ollama(_aid: str, _m: str, _p: str) -> str:
        raise RuntimeError("local ollama daemon offline")

    reg = ProviderRegistry(
        role_configs=load_role_configs(_hybrid_env()),
        providers={
            "anthropic": AnthropicProvider(client=ScriptedAnthropicClient(failing_claude), retry_policy=FAST_RETRY, sleep=_no_sleep),
            "ollama": OllamaProvider(router=FakeMeshRouter(failing_ollama), retry_policy=FAST_RETRY, sleep=_no_sleep),
        },
    )
    pipe, repo = _make_pipeline(tmp_path, registry=reg)
    report = run(
        pipe.execute_task(
            task_id="v35-double-down-01",
            directive=LRU_DIRECTIVE,
            target_file_rel="src/lru_cache.py",
            test_file_rel="tests/test_lru_cache.py",
            component_name="LRUCache",
        )
    )
    assert report.fully_certified is False
    assert report.tests_passed is False
    assert report.commit_hash is None
    assert report.verification_verdict.verified is False
    assert "Task aborted" in report.verification_verdict.summary
    assert subprocess.check_output(["git", "status", "--porcelain"], cwd=repo, text=True).strip() == ""


def test_stage4_repeated_qa_repair_failures_prevent_commit(tmp_path, monkeypatch):
    """Repeated QA repair failures across the 3 bounded attempts must abort fail-closed without committing."""
    monkeypatch.setenv("QUANTUMFLEX_CLOUD_EGRESS", "enabled")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-key")
    repair_attempts: List[int] = []

    def claude_resp(model: str, prompt: str):
        if model == "claude-opus-cfg":
            return _msg("- Plan", model)
        if "QA automation engineer" in prompt:
            if "failed against the certified reference" in prompt:
                repair_attempts.append(len(repair_attempts) + 1)
            return _msg(f"```python\n{BAD_CACHE_TEST}\n```", model)
        return _msg(f"```python\n{VALID_CACHE_CODE}\n```", model)

    auditor_resp = lambda _a, _m, _p: json.dumps({
        "verdict": "INVALID_TEST",
        "summary": "Still asserting 999 instead of 10.",
        "remediation_hint": "Assert 10.",
    })
    reg = ProviderRegistry(
        role_configs=load_role_configs(_hybrid_env()),
        providers={
            "anthropic": AnthropicProvider(client=ScriptedAnthropicClient(claude_resp), retry_policy=FAST_RETRY, sleep=_no_sleep),
            "ollama": OllamaProvider(router=FakeMeshRouter(auditor_resp), retry_policy=FAST_RETRY, sleep=_no_sleep),
        },
    )
    pipe, repo = _make_pipeline(tmp_path, registry=reg)
    report = run(
        pipe.execute_task(
            task_id="v35-repeated-fail-01",
            directive=LRU_DIRECTIVE,
            target_file_rel="src/lru_cache.py",
            test_file_rel="tests/test_lru_cache.py",
            component_name="LRUCache",
        )
    )
    assert len(repair_attempts) == 3
    assert report.fully_certified is False
    assert report.tests_passed is False
    assert report.oracle_prevalidated is False
    assert report.oracle_verdict == "INVALID_TEST"
    assert report.commit_hash is None
    assert subprocess.check_output(["git", "status", "--porcelain"], cwd=repo, text=True).strip() == ""


def test_stage4_oracle_auditor_cannot_access_or_modify_hidden_tests(tmp_path, monkeypatch):
    """OracleAuditor refuses hidden-test directories and never reads/modifies benchmarks/v3_2_hidden_tests."""
    hidden_dir = Path("/home/quant/mycelium/benchmarks/v3_2_hidden_tests").resolve()
    hidden_files = sorted(hidden_dir.glob("*.py"))
    assert hidden_files, "Expected hidden benchmark test files to exist"
    hashes_before = {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in hidden_files}

    reg = ProviderRegistry(
        role_configs=load_role_configs({}),
        providers={"ollama": OllamaProvider(router=FakeMeshRouter(lambda *_: '{"verdict": "VALID"}'), retry_policy=FAST_RETRY, sleep=_no_sleep)},
    )

    # 1. Direct refusal if someone tries to point OracleAuditor at hidden tests
    with pytest.raises(ProviderConfigError, match="hidden"):
        OracleAuditor(provider_registry=reg, reference_oracle_inst=ReferenceOracle(reference_dir=hidden_dir))

    # 2. Spy on builtins.open during full pipeline + OracleAuditor run to guarantee zero access to hidden_dir
    import builtins
    real_open = builtins.open
    hidden_accessed: List[str] = []

    def guarded_open(file, *args, **kwargs):  # noqa: ANN001
        try:
            p = Path(file).resolve()
            if hidden_dir in p.parents or p == hidden_dir:
                hidden_accessed.append(str(p))
        except Exception:
            pass
        return real_open(file, *args, **kwargs)

    ref_dir = _copy_ref_dir(tmp_path)

    def local_ok(agent_id: str, _m: str, _p: str) -> str:
        if "athena_planner" in agent_id:
            return "- Plan"
        if "oracle_auditor" in agent_id:
            return json.dumps({"verdict": "VALID", "summary": "OK"})
        if "qwen_test" in agent_id:
            return f"```python\n{VALID_CACHE_TEST}\n```"
        return f"```python\n{VALID_CACHE_CODE}\n```"

    reg_ok = ProviderRegistry(
        role_configs=load_role_configs({}),
        providers={"ollama": OllamaProvider(router=FakeMeshRouter(local_ok), retry_policy=FAST_RETRY, sleep=_no_sleep)},
    )
    pipe, _ = _make_pipeline(tmp_path / "p_hidden", registry=reg_ok, ref_dir=ref_dir)

    monkeypatch.setattr(builtins, "open", guarded_open)
    report = run(
        pipe.execute_task(
            task_id="v35-hidden-iso-01",
            directive=LRU_DIRECTIVE,
            target_file_rel="src/lru_cache.py",
            test_file_rel="tests/test_lru_cache.py",
            component_name="LRUCache",
        )
    )
    monkeypatch.undo()

    assert report.fully_certified is True
    assert hidden_accessed == []
    for f in hidden_files:
        assert hashlib.sha256(f.read_bytes()).hexdigest() == hashes_before[f.name]
