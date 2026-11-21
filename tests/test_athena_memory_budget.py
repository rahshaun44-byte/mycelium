"""Tests for Athena 8GB RAM context bounding and Ollama budget configuration."""

from __future__ import annotations

from mcp_layer import athena_api


def test_bound_rag_context_preserves_short_text() -> None:
    text = "short evidence\nline 2"
    assert athena_api._bound_rag_context(text, max_chars=100) == text


def test_bound_rag_context_truncates_at_line_boundary() -> None:
    lines = [f"chunk-{i}: " + ("x" * 40) for i in range(10)]
    text = "\n".join(lines)
    bounded = athena_api._bound_rag_context(text, max_chars=120)
    assert "context truncated" in bounded
    assert len(bounded) < len(text)


def test_athena_memory_budget_defaults() -> None:
    assert 512 <= athena_api.ATHENA_NUM_CTX <= 8192
    assert 64 <= athena_api.ATHENA_NUM_PREDICT <= 1024
    assert athena_api.ATHENA_MAX_CONTEXT_CHARS >= 1000
