# mcp_layer/providers/__init__.py
"""QuantumFlex v3.5 — Sovereign Hybrid Intelligence & Pluggable Model Provider Fabric."""

from mcp_layer.providers.base import (
    GenerationResult,
    LLMProvider,
    ProviderAuthError,
    ProviderBadRequestError,
    ProviderConfigError,
    ProviderConnectionError,
    ProviderError,
    ProviderHealth,
    ProviderRateLimitError,
    ProviderResponseError,
    ProviderRole,
    ProviderServerError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    RetryPolicy,
    TokenLedger,
)
from mcp_layer.providers.agent_failure_analyzer import FailureCategory
from mcp_layer.providers.autonomous_failure_recovery import (
    AutonomousFailureRecoveryEngine,
    RecoveryDirective,
    RevalidationRecord,
)
from mcp_layer.providers.independent_verifier import (
    IndependentVerificationAgent,
    IndependentVerificationResult,
)
from mcp_layer.providers.ollama_provider import OllamaProvider
from mcp_layer.providers.oracle_auditor import OracleAuditor, OracleAuditResult, OracleVerdict
from mcp_layer.providers.provider_registry import ProviderRegistry, RoleConfig, load_role_configs
from mcp_layer.providers.qa_test_architect import (
    MethodSpec,
    QATestArchitect,
    SpecificationContract,
    TestCoverageReport,
    evaluate_test_coverage,
    extract_specification_contract,
)

__all__ = [
    "AutonomousFailureRecoveryEngine",
    "FailureCategory",
    "GenerationResult",
    "IndependentVerificationAgent",
    "IndependentVerificationResult",
    "LLMProvider",
    "MethodSpec",
    "OllamaProvider",
    "OracleAuditResult",
    "OracleAuditor",
    "OracleVerdict",
    "ProviderAuthError",
    "ProviderBadRequestError",
    "ProviderConfigError",
    "ProviderConnectionError",
    "ProviderError",
    "ProviderHealth",
    "ProviderRateLimitError",
    "ProviderRegistry",
    "ProviderResponseError",
    "ProviderRole",
    "ProviderServerError",
    "ProviderTimeoutError",
    "ProviderUnavailableError",
    "QATestArchitect",
    "RecoveryDirective",
    "RetryPolicy",
    "RevalidationRecord",
    "RoleConfig",
    "SpecificationContract",
    "TestCoverageReport",
    "TokenLedger",
    "evaluate_test_coverage",
    "extract_specification_contract",
    "load_role_configs",
]
