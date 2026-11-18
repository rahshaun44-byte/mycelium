# QuantumFlex v3.5 — Sovereign Hybrid Intelligence & Pluggable Model Provider Fabric

> Intelligence may be outsourced. Execution, verification, security, and ownership remain under QuantumFlex control.

**Status:** Stage 1 (provider abstraction) and Stage 2 (Anthropic adapter, mocked) complete. Not yet wired into the SWE pipeline.

## Layout

```
mcp_layer/providers/
  base.py                  LLMProvider protocol, GenerationResult, error taxonomy, RetryPolicy, TokenLedger
  anthropic_provider.py    Official SDK (AsyncAnthropic), egress-gated, config-resolved model IDs
  ollama_provider.py       Wraps the unchanged MeshRouter (mesh failover, breakers, audit ledger preserved)
  placeholder_providers.py OpenAI / Gemini slots. Always report unavailable, so routing falls back to local
  provider_registry.py     Role routing, local fallback, invariants, telemetry
```

## Configuration

```bash
# Default with nothing set: all roles local (equivalent to v3.4).
QUANTUMFLEX_CLOUD_EGRESS=enabled          # required for ANY cloud call; default is zero-WAN
ANTHROPIC_API_KEY=...                     # your own official API key; never a Pro/Max session token

QUANTUMFLEX_ARCHITECT_PROVIDER=anthropic   QUANTUMFLEX_ARCHITECT_MODEL=<opus-model-id>
QUANTUMFLEX_DEVELOPER_PROVIDER=anthropic   QUANTUMFLEX_DEVELOPER_MODEL=<sonnet-model-id>
QUANTUMFLEX_QA_PROVIDER=anthropic          QUANTUMFLEX_QA_MODEL=<sonnet-model-id>
QUANTUMFLEX_ORACLE_AUDITOR_PROVIDER=ollama # must differ from QA provider+model (I2)
QUANTUMFLEX_VERIFICATION_PROVIDER=ollama   # must be local (I1)
# Optional per-role local fallback: QUANTUMFLEX_<ROLE>_LOCAL_MODEL (defaults mirror v3.4 choices)
```

## Enforced invariants

| ID | Rule | Enforcement |
|---|---|---|
| I1 | Verification provider is local | `validate()` violation and a hard `ProviderConfigError` at call time |
| I2 | Oracle Auditor ≠ QA Generator (provider+model) | `validate()` violation |
| I3 | Any cloud failure degrades to the role's local model | `generate_for_role` (can be disabled per call for controlled experiments) |
| I4 | No cloud call without explicit egress opt-in | `AnthropicProvider._assert_usable` (the client is never touched) |
| I5 | AST Guard, Reference Oracle, and hidden tests never pass through the fabric | They are deterministic code, not provider roles |

## Verification (2026-11-18)

| Check | Result |
|---|---|
| `tests/test_v3_5_provider_fabric.py` (mocked, no spend) | 22 passed |
| Provider Independence, real SDK, WAN blocked at socket layer | All 6 roles completed locally; SDK egress attempt was denied |
| Provider Independence, **live** Ollama (`QF_LIVE_PROVIDER_TEST=1`) | Passed: cloud unreachable, served by `qwen2.5-coder:7b` on qfx-yoga |
| v3.4 regression (oracle guards, six conditions, attribution) | 21 passed |
| v3.4 frozen snapshot checksums | All OK |

## Notes and deviations
- `generate()` returns `GenerationResult` rather than `str`. The text is `.text`. This is needed for token accounting and per-call model and provider telemetry.
- The installed SDK (`anthropic==2.10.0`) has no `temperature` parameter on `messages.create`. The adapter passes temperature only when the SDK signature accepts it, and records `temperature_applied`.
- Ollama input tokens are reported as 0 because MeshRouter only surfaces `eval_count`.

## Next stages
3. Route pipeline `dispatch_inference` calls through `ProviderRegistry.generate_for_role`, keeping the v3.4 gates byte-identical.
4. Independent Oracle Auditor: given the spec, reference, and tests only, never the QA generator's reasoning.
5. Controlled benchmark against the frozen v3.4 baseline, with success counted only on hidden-invariant pass, and a per-task verification contract record.
