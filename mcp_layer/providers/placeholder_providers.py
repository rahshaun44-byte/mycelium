# mcp_layer/providers/placeholder_providers.py
"""
Reserved provider slots (OpenAI, Gemini).

These are intentionally NOT implemented yet. They exist so that configuration
naming them is recognised, and so the registry degrades to the local fallback
with an explicit reason instead of failing obscurely. Replace with real
adapters (official SDKs) and mocked tests before enabling.
"""

from __future__ import annotations

from typing import Optional

from mcp_layer.providers.base import GenerationResult, ProviderHealth, ProviderUnavailableError


class _UnimplementedCloudProvider:
    name = "unimplemented"
    is_local = False

    def __init__(self, *, default_model: Optional[str] = None, **_: object) -> None:
        self.default_model = default_model

    async def generate(self, prompt: str, system: str = "", temperature: float = 0.2, **_: object) -> GenerationResult:
        raise ProviderUnavailableError(f"{self.name} adapter not implemented yet", provider=self.name)

    async def health_check(self) -> ProviderHealth:
        return ProviderHealth(self.name, healthy=False, is_local=False, reason="adapter not implemented")


class OpenAIProvider(_UnimplementedCloudProvider):
    name = "openai"


class GeminiProvider(_UnimplementedCloudProvider):
    name = "gemini"
