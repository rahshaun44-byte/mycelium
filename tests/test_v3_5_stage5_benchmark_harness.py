# tests/test_v3_5_stage5_benchmark_harness.py
"""
QuantumFlex v3.5 Stage 5 — Controlled Hybrid Intelligence Evaluation Harness Tests
==================================================================================
Tests all 3 configurations (local_only, claude_arch_dev, claude_arch_dev_qa),
all 7 mandatory metrics, Condition-6 honest scoring (hidden test failures never
counted as verified success), Oracle False Rejection Rate calculation, spend
authorization fail-closed gates, budget ceiling enforcement, and offline recovery.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, List

import anthropic
import httpx
import pytest

from mcp_layer.autonomous_swe_pipeline import AutonomousSWEPipeline
from mcp_layer.execution.transaction_manager import WorktreeTransactionManager
from mcp_layer.mesh_router import InferenceResult
from mcp_layer.providers import OracleAuditor, ProviderConfigError, ProviderRegistry, RetryPolicy, load_role_configs
from mcp_layer.providers.anthropic_provider import AnthropicProvider
from mcp_layer.providers.ollama_provider import OllamaProvider
from mcp_layer.reference_oracle import ReferenceOracle
from mcp_layer.shared_working_memory import SharedWorkingMemory
from scripts import benchmark_v3_5_hybrid_evaluation as bench_v35

FAST_RETRY = RetryPolicy(max_attempts=1, base_delay_sec=0.0, max_delay_sec=0.0, jitter=0.0)
_REQ = httpx.Request("POST", "https://api.anthropic.com/v1/messages")

# Passes weak public LRU test, FAILS hidden invariant (e.g., ignores capacity <= 0 and wrong eviction)
SHALLOW_LRU_CODE = """
class LRUCache:
    def __init__(self, capacity: int) -> None:
        self.capacity = capacity
        self._d = {}

    def get(self, key):
        return self._d.get(key, None)

    def put(self, key, value) -> None:
        self._d[key] = value

    def size(self) -> int:
        return len(self._d)

    def clear(self) -> None:
        self._d.clear()
""".strip()

FULL_LRU_CODE = """
from collections import OrderedDict

class LRUCache:
    def __init__(self, capacity: int) -> None:
        self.capacity = capacity
        self._cache = OrderedDict()

    def get(self, key):
        if key not in self._cache:
            return None
        self._cache.move_to_end(key)
        return self._cache[key]

    def put(self, key, value) -> None:
        if self.capacity <= 0:
            return
        if key in self._cache:
            self._cache.move_to_end(key)
        self._cache[key] = value
        if len(self._cache) > self.capacity:
            self._cache.popitem(last=False)

    def size(self) -> int:
        return len(self._cache)

    def clear(self) -> None:
        self._cache.clear()
""".strip()

SHALLOW_LRU_TEST = """
def test_lru_smoke():
    c = LRUCache(2)
    c.put("k", 1)
    assert c.get("k") == 1
""".strip()

# Notice BENCHMARK_TASKS uses T01=LRUCache and T02=TokenBucketRateLimiter!
FULL_LIMITER_CODE = """
import time

class TokenBucketRateLimiter:
    def __init__(self, capacity: float, fill_rate: float) -> None:
        self.capacity = float(capacity)
        self.fill_rate = float(fill_rate)
        self.tokens = float(capacity)
        self.last_time = time.monotonic()

    def _refill(self) -> None:
        now = time.monotonic()
        elapsed = max(0.0, now - self.last_time)
        self.tokens = min(self.capacity, self.tokens + elapsed * self.fill_rate)
        self.last_time = now

    def acquire(self, tokens: float = 1.0) -> bool:
        self._refill()
        if self.tokens >= tokens:
            self.tokens -= tokens
            return True
        return False

    def get_available_tokens(self) -> float:
        self._refill()
        return self.tokens

    def reset(self) -> None:
        self.tokens = self.capacity
        self.last_time = time.monotonic()
""".strip()

FULL_LIMITER_TEST = """
def test_limiter_basic():
    rl = TokenBucketRateLimiter(5.0, 2.0)
    assert rl.acquire(3.0) is True
    assert rl.acquire(3.0) is False
""".strip()

BAD_LIMITER_TEST = """
def test_limiter_bad():
    rl = TokenBucketRateLimiter(5.0, 2.0)
    assert rl.get_available_tokens() == 9999.0
""".strip()


def _init_temp_git(base: Path) -> Path:
    repo = base / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@qf.local"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "QF"], cwd=repo, check=True, capture_output=True)
    (repo / "README.md").write_text("bench\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".worktrees/\nlogs/\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md", ".gitignore"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    return repo


def _msg(text: str, model: str) -> Any:
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=text)],
        model=model,
        stop_reason="end_turn",
        usage=SimpleNamespace(input_tokens=1000, output_tokens=500),
    )


class ScriptedClaude:
    def __init__(self, fn: Callable[[str, str], Any]) -> None:
        self._fn = fn
        self.messages = self

    async def create(self, *, model, max_tokens, messages, system=None, timeout=None):  # noqa: ANN001
        if os.environ.get("ANTHROPIC_BASE_URL") == "https://203.0.113.10":
            raise anthropic.APIConnectionError(request=_REQ)
        return self._fn(model, messages[0]["content"])


class FakeRouter:
    def __init__(self, fn: Callable[[str, str, str], str]) -> None:
        self._fn = fn
        self.registry = SimpleNamespace(refresh_once=self._noop)

    async def _noop(self) -> None:
        return None

    async def dispatch_inference(self, agent_id, prompt, priority=None, requested_model=None, system_prompt=None, timeout_sec=None, options=None):
        model = requested_model or "qwen2.5-coder:7b"
        return InferenceResult(
            status="OK",
            target_node="qfx-yoga",
            model=model,
            response_text=self._fn(agent_id, model, prompt),
            latency_ms=4.0,
            tokens_evaluated=15,
            eval_duration_ms=2.0,
        )


# ── 1. Spend authorization gates ─────────────────────────────────────────────
def test_stage5_refuses_live_claude_without_explicit_authorization(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("QF_ALLOW_CLOUD_EGRESS", raising=False)
    monkeypatch.setenv("QUANTUMFLEX_ARCHITECT_MODEL", "cfg-opus")
    monkeypatch.setenv("QUANTUMFLEX_DEVELOPER_MODEL", "cfg-sonnet")
    monkeypatch.setenv("QUANTUMFLEX_QA_MODEL", "cfg-sonnet")

    specs = [bench_v35.build_config_env("claude_arch_dev")]
    with pytest.raises(PermissionError, match="NOT authorized"):
        bench_v35.assert_live_cloud_authorized(specs, authorize_live_claude=False)

    with pytest.raises(PermissionError, match="egress is disabled"):
        bench_v35.assert_live_cloud_authorized(specs, authorize_live_claude=True)

    monkeypatch.setenv("QF_ALLOW_CLOUD_EGRESS", "1")
    with pytest.raises(PermissionError, match="ANTHROPIC_API_KEY"):
        bench_v35.assert_live_cloud_authorized(specs, authorize_live_claude=True)

    # Also refuses missing configured model ID (forces config resolution, never hardcoded)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.delenv("QUANTUMFLEX_DEVELOPER_MODEL", raising=False)
    specs_missing = [bench_v35.build_config_env("claude_arch_dev")]
    with pytest.raises(ProviderConfigError, match="Never hardcode Claude model IDs"):
        bench_v35.assert_live_cloud_authorized(specs_missing, authorize_live_claude=True)

    # Local-only passes without cloud authorization
    bench_v35.assert_live_cloud_authorized(
        [bench_v35.build_config_env("local_only")], authorize_live_claude=False
    )


# ── 2. Full 3-config controlled evaluation & all 7 metrics ───────────────────
def test_stage5_three_config_evaluation_and_all_seven_metrics(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANTUMFLEX_CLOUD_EGRESS", "enabled")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setenv("QUANTUMFLEX_ARCHITECT_MODEL", "claude-opus-test")
    monkeypatch.setenv("QUANTUMFLEX_DEVELOPER_MODEL", "claude-sonnet-test")
    monkeypatch.setenv("QUANTUMFLEX_QA_MODEL", "claude-sonnet-test")

    repo = _init_temp_git(tmp_path)
    out_json = tmp_path / "stage5_telemetry.json"

    def factory(spec: bench_v35.EvaluationConfigSpec):
        merged = dict(os.environ)
        merged.update(spec.env_overrides)
        cfgs = load_role_configs(merged)

        def claude_handler(model: str, prompt: str) -> Any:
            if "Architectural Plan" in prompt:
                return _msg("- Clear architectural contract", model)
            if "QA automation engineer" in prompt:
                if "TokenBucketRateLimiter" in prompt or "token_bucket_limiter" in prompt:
                    return _msg(f"```python\n{FULL_LIMITER_TEST}\n```", model)
                return _msg(f"```python\n{SHALLOW_LRU_TEST}\n```", model)
            if "TokenBucketRateLimiter" in prompt or "token_bucket_limiter" in prompt:
                return _msg(f"```python\n{FULL_LIMITER_CODE}\n```", model)
            return _msg(f"```python\n{FULL_LRU_CODE}\n```", model)

        def ollama_handler(agent_id: str, _model: str, prompt: str) -> str:
            if "athena_planner" in agent_id:
                return "- Local Athena plan"
            if "oracle_auditor" in agent_id:
                # For local_only + T02: simulate AMBIGUOUS_SPEC false rejection on invalid/disputed spec
                if "Reference Execution Outcome: FAILED" in prompt:
                    if spec.name == "local_only":
                        return json.dumps({"verdict": "AMBIGUOUS_SPEC", "summary": "Spec ambiguous on fill rate."})
                    return json.dumps({"verdict": "INVALID_TEST", "summary": "Expected 9999 contradicts spec."})
                return json.dumps({"verdict": "VALID", "summary": "Matches specification and reference."})
            if "qwen_test" in agent_id or "oracle_repair" in agent_id:
                if "TokenBucketRateLimiter" in prompt or "token_bucket_limiter" in prompt:
                    # local QA generates broken test on initial attempt for claude_arch_dev & local_only
                    if spec.name == "local_only" or "qwen_test" in agent_id and "failed against" not in prompt and spec.name == "claude_arch_dev":
                        return f"```python\n{BAD_LIMITER_TEST}\n```"
                    return f"```python\n{FULL_LIMITER_TEST}\n```"
                return f"```python\n{SHALLOW_LRU_TEST}\n```"
            # Developer fallback / local_only
            if "TokenBucketRateLimiter" in prompt or "token_bucket_limiter" in prompt:
                return f"```python\n{FULL_LIMITER_CODE}\n```"
            # local_only writes shallow LRU (passes weak test, FAILS hidden tests!), while Claude configs write full LRU
            if spec.name == "local_only" and "offline-probe" not in agent_id:
                # When offline-probe runs, let it pass full LRU via generic prompt detection
                return f"```python\n{SHALLOW_LRU_CODE}\n```"
            return f"```python\n{FULL_LRU_CODE}\n```"

        # Wait: ensure offline probe for local_only tests recovery with full LRU too
        def ollama_offline_safe(agent_id: str, model: str, prompt: str) -> str:
            if agent_id.startswith("offline-probe-") and "LRUCache" in prompt and "qwen_test" not in agent_id and "oracle_auditor" not in agent_id and "athena_planner" not in agent_id:
                return f"```python\n{FULL_LRU_CODE}\n```"
            return ollama_handler(agent_id, model, prompt)

        reg = ProviderRegistry(
            role_configs=cfgs,
            providers={
                "anthropic": AnthropicProvider(client=ScriptedClaude(claude_handler), retry_policy=FAST_RETRY),
                "ollama": OllamaProvider(router=FakeRouter(ollama_offline_safe), retry_policy=FAST_RETRY),
            },
        )
        oracle = ReferenceOracle()
        auditor = OracleAuditor(provider_registry=reg, reference_oracle_inst=oracle)
        pipe = AutonomousSWEPipeline(
            tx_manager=WorktreeTransactionManager(workspace_root=repo),
            memory=SharedWorkingMemory(ledger_path=tmp_path / f"mem_{spec.name}.jsonl"),
            reference_oracle_inst=oracle,
            provider_registry=reg,
            oracle_auditor=auditor,
            audit_log=tmp_path / f"audit_{spec.name}.jsonl",
            workspace_root=repo,
        )
        return pipe, reg

    payload = asyncio.run(
        bench_v35.run_evaluation(
            config_names=bench_v35.ALL_CONFIG_NAMES,
            runs=2,
            task_limit=2,  # T01 LRUCache + T02 TokenBucketRateLimiter across 2 runs = 4 trials per config
            authorize_live_claude=True,
            max_budget_usd=5.0,
            include_offline_probe=True,
            output_path=out_json,
            workspace_root=repo,
            pipeline_factory=factory,
        )
    )

    assert out_json.exists()
    by_name = {s["config_name"]: s for s in payload["summaries"]}
    assert set(by_name.keys()) == {"local_only", "claude_arch_dev", "claude_arch_dev_qa"}

    # 1. local_only:
    # - T01 committed shallow LRU (public=True) -> FAILS hidden invariants -> verified_success MUST be 0%! (Condition 6)
    # - T02 hit AMBIGUOUS_SPEC rejection -> oracle_false_rejection_rate_pct == 100.0%!
    loc = by_name["local_only"]
    assert loc["verified_success_rate_mean_pct"] == 0.0
    assert loc["hidden_invariant_survival_mean_pct"] == 0.0
    assert loc["oracle_false_rejection_rate_pct"] == 100.0
    assert loc["total_cost_usd"] == 0.0
    assert loc["cost_per_verified_task_usd"] is None
    assert loc["offline_recovery_passed"] is True
    assert loc["workspace_contamination_events"] == 0

    # 2. claude_arch_dev:
    # - Claude develops both T01 and T02 correctly; local QA fails T02 initially then oracle_repair fixes it!
    # - Both pass hidden tests -> 100% verified success, 0% false rejection!
    cad = by_name["claude_arch_dev"]
    assert cad["verified_success_rate_mean_pct"] == 100.0
    assert cad["hidden_invariant_survival_mean_pct"] == 100.0
    assert cad["oracle_false_rejection_rate_pct"] == 0.0
    assert cad["total_cost_usd"] > 0.0
    assert cad["cost_per_verified_task_usd"] > 0.0
    assert cad["offline_recovery_passed"] is True
    assert cad["workspace_contamination_events"] == 0

    # 3. claude_arch_dev_qa:
    # - Claude Arch/Dev/QA + local Amara Auditor/Verification -> 100% first-attempt verified, hidden 100%
    cadq = by_name["claude_arch_dev_qa"]
    assert cadq["verified_success_rate_mean_pct"] == 100.0
    assert cadq["first_attempt_success_mean_pct"] == 100.0
    assert cadq["hidden_invariant_survival_mean_pct"] == 100.0
    assert cadq["cost_per_verified_task_usd"] > cad["cost_per_verified_task_usd"]  # QA also used Claude
    assert cadq["offline_recovery_passed"] is True
    assert cadq["workspace_contamination_events"] == 0

    # Confirm primary workspace has no benchmark code leaks
    assert not (Path("/home/quant/mycelium/src/lru_cache.py")).exists()
    assert not (Path("/home/quant/mycelium/tests/test_lru_cache.py")).exists()


# ── 3. Budget ceiling stops further spending fail-closed ─────────────────────
def test_stage5_budget_ceiling_aborts_cleanly(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANTUMFLEX_CLOUD_EGRESS", "enabled")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setenv("QUANTUMFLEX_ARCHITECT_MODEL", "claude-opus-test")
    monkeypatch.setenv("QUANTUMFLEX_DEVELOPER_MODEL", "claude-sonnet-test")
    monkeypatch.setenv("QUANTUMFLEX_QA_MODEL", "claude-sonnet-test")

    repo = _init_temp_git(tmp_path)

    def factory(spec):
        merged = dict(os.environ)
        merged.update(spec.env_overrides)
        cfgs = load_role_configs(merged)
        claude = ScriptedClaude(
            lambda m, p: _msg("- Plan", m) if "Plan" in p else _msg(f"```python\n{FULL_LRU_CODE}\n```", m)
        )
        reg = ProviderRegistry(
            role_configs=cfgs,
            providers={
                "anthropic": AnthropicProvider(client=claude, retry_policy=FAST_RETRY),
                "ollama": OllamaProvider(
                    router=FakeRouter(
                        lambda a, m, p: json.dumps({"verdict": "VALID"}) if "oracle_auditor" in a else f"```python\n{SHALLOW_LRU_TEST}\n```"
                    ),
                    retry_policy=FAST_RETRY,
                ),
            },
        )
        oracle = ReferenceOracle()
        pipe = AutonomousSWEPipeline(
            tx_manager=WorktreeTransactionManager(workspace_root=repo),
            memory=SharedWorkingMemory(ledger_path=tmp_path / "m.jsonl"),
            reference_oracle_inst=oracle,
            provider_registry=reg,
            oracle_auditor=OracleAuditor(provider_registry=reg, reference_oracle_inst=oracle),
            audit_log=tmp_path / "a.jsonl",
            workspace_root=repo,
        )
        return pipe, reg

    payload = asyncio.run(
        bench_v35.run_evaluation(
            config_names=("claude_arch_dev",),
            runs=1,
            task_limit=3,
            authorize_live_claude=True,
            max_budget_usd=0.0001,  # Exceeded on task 1 -> stops before tasks 2 and 3
            include_offline_probe=False,
            output_path=tmp_path / "budget.json",
            workspace_root=repo,
            pipeline_factory=factory,
        )
    )
    assert payload["summaries"][0]["total_tasks"] == 1
