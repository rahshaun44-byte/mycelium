"""Unit and property tests for Kalshi Market Data & Epistemic Oracle (`src/connectors/kalshi_oracle.py`)."""

from __future__ import annotations

import time
from pathlib import Path
import pytest

from src.connectors.kalshi_oracle import (
    KalshiMarketQuote,
    KalshiPublicClient,
    KalshiTruthOracle,
    MaximaxCandidate,
)
from src.truth_gate import (
    EvidenceProvenance,
    GhostSinkPreserver,
    TruthDecision,
    TruthLogGate,
)


def _make_dummy_quote(
    ticker: str = "KXTEST-01",
    yes_bid: float = 0.20,
    yes_ask: float = 0.24,
    last_price: float = 0.22,
    open_interest: float = 500.0,
    status: str = "active",
) -> KalshiMarketQuote:
    return KalshiMarketQuote(
        ticker=ticker,
        event_ticker="KXEVENT-01",
        title="Will Test Event Occur?",
        status=status,
        yes_bid=yes_bid,
        yes_ask=yes_ask,
        last_price=last_price,
        open_interest=open_interest,
        volume_24h=1200.0,
        expiration_time="2026-12-31T23:59:59Z",
        fetched_at=time.time(),
    )


def test_kalshi_market_quote_properties() -> None:
    q = _make_dummy_quote(yes_bid=0.10, yes_ask=0.14)
    assert pytest.approx(q.mid_price, rel=1e-4) == 0.12
    # Maximax multiplier: 1.0 / 0.14 = ~7.14x
    assert pytest.approx(q.max_payout_multiplier, rel=1e-2) == 7.14


def test_truth_gate_ingestion_preserves_third_party_advisory_invariant(tmp_path: Path) -> None:
    sink = GhostSinkPreserver(ledger_path=tmp_path / "ghost_ledger.jsonl")
    gate = TruthLogGate(ghost_sink=sink)
    oracle = KalshiTruthOracle(truth_gate=gate)

    quote = _make_dummy_quote()
    decision, record = oracle.ingest_quote_to_truth_gate(quote, model_probability=0.35)

    # Invariant: THIRD_PARTY_ADVISORY must NEVER evaluate to VERIFIED (+1)
    assert decision is TruthDecision.UNKNOWN
    assert int(decision) == 0
    assert record.decision == "UNKNOWN"
    assert record.provenance == EvidenceProvenance.THIRD_PARTY_ADVISORY.value
    assert "non_authoritative_provenance_cannot_verify" in record.reason

    # Verify fail-closed Ghost Sink preservation
    chain_ok, count, _ = sink.verify_chain()
    assert chain_ok is True
    assert count == 1


def test_bounded_maximax_and_kelly_evaluation(tmp_path: Path) -> None:
    sink = GhostSinkPreserver(ledger_path=tmp_path / "ghost_ledger.jsonl")
    gate = TruthLogGate(ghost_sink=sink)
    oracle = KalshiTruthOracle(truth_gate=gate, min_edge_threshold=0.05, max_kelly_fraction=0.02)

    # Market mid is 0.22, model is 0.40 -> Edge = 0.18 > 0.05
    quote = _make_dummy_quote(yes_bid=0.20, yes_ask=0.24, last_price=0.22)
    candidate = oracle.evaluate_maximax_candidate(quote, model_probability=0.40)

    assert candidate is not None
    assert candidate.ticker == "KXTEST-01" if hasattr(candidate, "ticker") else candidate.quote.ticker == "KXTEST-01"
    assert pytest.approx(candidate.edge, rel=1e-3) == 0.18
    # Maximax upside multiplier: 1.0 / 0.24 = ~4.17x
    assert pytest.approx(candidate.maximax_multiplier, rel=1e-2) == 4.17
    # Half-Kelly capped at 2%
    assert 0.0 < candidate.fractional_kelly_pct <= 2.0


def test_maximax_rejects_insufficient_edge_or_negative_ev(tmp_path: Path) -> None:
    sink = GhostSinkPreserver(ledger_path=tmp_path / "ghost_ledger.jsonl")
    gate = TruthLogGate(ghost_sink=sink)
    oracle = KalshiTruthOracle(truth_gate=gate, min_edge_threshold=0.05)

    # Market mid is 0.50, model is 0.52 -> Edge 0.02 < 0.05 (Insufficient edge)
    quote = _make_dummy_quote(yes_bid=0.49, yes_ask=0.51, last_price=0.50)
    candidate = oracle.evaluate_maximax_candidate(quote, model_probability=0.52)
    assert candidate is None

    # Market mid is 0.60, model is 0.40 -> Negative EV (Edge is negative)
    candidate_neg = oracle.evaluate_maximax_candidate(quote, model_probability=0.40)
    assert candidate_neg is None


def test_maximax_sorting_order(tmp_path: Path) -> None:
    sink = GhostSinkPreserver(ledger_path=tmp_path / "ghost_ledger.jsonl")
    gate = TruthLogGate(ghost_sink=sink)
    oracle = KalshiTruthOracle(truth_gate=gate, min_edge_threshold=0.05)

    # Opportunity A: yes_ask = 0.10 -> 10x upside
    quote_a = _make_dummy_quote(ticker="A-10X", yes_bid=0.08, yes_ask=0.10, last_price=0.09)
    # Opportunity B: yes_ask = 0.25 -> 4x upside
    quote_b = _make_dummy_quote(ticker="B-4X", yes_bid=0.23, yes_ask=0.25, last_price=0.24)

    cand_a = oracle.evaluate_maximax_candidate(quote_a, model_probability=0.25)
    cand_b = oracle.evaluate_maximax_candidate(quote_b, model_probability=0.40)
    assert cand_a is not None and cand_b is not None

    candidates = [cand_b, cand_a]
    candidates.sort(key=lambda c: c.maximax_multiplier, reverse=True)

    # Maximax ranks highest upside multiplier first
    assert candidates[0].quote.ticker == "A-10X"
    assert candidates[1].quote.ticker == "B-4X"
    assert candidates[0].maximax_multiplier > candidates[1].maximax_multiplier
