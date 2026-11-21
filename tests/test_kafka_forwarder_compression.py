"""Tests for Kafka telemetry forwarder compression configuration and fallback."""

from __future__ import annotations

from scripts import qf_kafka_telemetry_forwarder as fwd


def test_resolve_compression_none_and_invalid() -> None:
    assert fwd._resolve_compression_type("none") is None
    assert fwd._resolve_compression_type("") is None
    assert fwd._resolve_compression_type("bogus-codec") is None


def test_resolve_compression_gzip_builtin() -> None:
    assert fwd._resolve_compression_type("gzip") == "gzip"
    assert fwd._resolve_compression_type(" GZIP ") == "gzip"


def test_resolve_compression_lz4_and_zstd_installed() -> None:
    assert fwd._resolve_compression_type("lz4") == "lz4"
    assert fwd._resolve_compression_type("zstd") == "zstd"


def test_resolve_compression_missing_optional_codec_falls_back(monkeypatch) -> None:
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name in ("lz4.frame", "zstandard"):
            raise ImportError(f"simulated missing {name}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    assert fwd._resolve_compression_type("lz4") is None
    assert fwd._resolve_compression_type("zstd") is None
