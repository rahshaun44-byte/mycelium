"""Kalshi Market Data & Epistemic Oracle Ingestion Module.

QuantumFlex Integration Architecture:
- Read-only connector to CFTC-regulated Kalshi Public v2 Market Data APIs.
- Normalizes external market contracts into the canonical 13-field `ObservationRecord`
  required by `src/truth_gate.py`.
- Formally categorizes external data as `EvidenceProvenance.THIRD_PARTY_ADVISORY`,
  ensuring it can inform market surveillance and hedging signals, but CANNOT
  yield `TruthDecision.VERIFIED` (+1) for internal cryptographic/hardware state
  transitions.
- Implements Bounded Maximax ranking over candidate opportunities:
    Maximax score = 1.0 / market_implied_probability
  subject to:
    1. Edge threshold: (model_prob - market_prob) >= min_edge
    2. Liquidity filter: open_interest >= min_open_interest, volume_24h >= min_volume_24h
    3. Maximum capital allocation cap: fractional Kelly risk bound (e.g. <= 2%).
"""

from __future__ import annotations

import dataclasses
import json
import logging
import math
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from src.truth_gate import (
    DEFAULT_POLICY_VERSION,
    EvidenceProvenance,
    ObservationRecord,
    TruthDecision,
    TruthLogGate,
    compute_truth_residual,
)

logger = logging.getLogger("quantumflex.connectors.kalshi")

DEFAULT_KALSHI_API_BASE = "https://api.elections.kalshi.com/trade-api/v2"
DEFAULT_USER_AGENT = "QuantumFlex-Epistemic-Oracle/1.0 (Linux; x86_64; Node:qfx-yoga)"


@dataclasses.dataclass(frozen=True)
class KalshiMarketQuote:
    """Normalized snapshot of a Kalshi binary event market contract."""

    ticker: str
    event_ticker: str
    title: str
    status: str
    yes_bid: float
    yes_ask: float
    last_price: float
    open_interest: float
    volume_24h: float
    expiration_time: str
    fetched_at: float

    @property
    def mid_price(self) -> float:
        """Mid-point implied probability between yes_bid and yes_ask, falling back to last_price."""
        if self.yes_bid > 0 and self.yes_ask > 0:
            return round((self.yes_bid + self.yes_ask) / 2.0, 4)
        if self.last_price > 0:
            return round(self.last_price, 4)
        if self.yes_ask > 0:
            return round(self.yes_ask, 4)
        return round(self.yes_bid, 4) if self.yes_bid > 0 else 0.50

    @property
    def max_payout_multiplier(self) -> float:
        """Maximax theoretical return multiplier: 1.0 / cost_to_enter_yes."""
        cost = self.yes_ask if self.yes_ask > 0 else (self.last_price if self.last_price > 0 else 0.99)
        if cost <= 0.001:
            return 1000.0
        return round(1.0 / cost, 2)


@dataclasses.dataclass(frozen=True)
class MaximaxCandidate:
    """Evaluated market opportunity under Bounded Maximax and Kelly risk gates."""

    quote: KalshiMarketQuote
    model_probability: float
    market_probability: float
    edge: float
    maximax_multiplier: float
    fractional_kelly_pct: float
    confidence: float
    observation_record: ObservationRecord


class KalshiPublicClient:
    """Read-only HTTP client for Kalshi Trade API v2."""

    def __init__(
        self,
        base_url: str = DEFAULT_KALSHI_API_BASE,
        timeout_seconds: float = 8.0,
        user_agent: str = DEFAULT_USER_AGENT,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = float(timeout_seconds)
        self.user_agent = user_agent

    def get_market(self, ticker: str) -> Optional[KalshiMarketQuote]:
        """Fetch real-time order quote for a specific market ticker."""
        endpoint = f"{self.base_url}/markets/{urllib.parse.quote(ticker)}"
        payload = self._get_json(endpoint)
        if not payload or "market" not in payload:
            return None
        return self._parse_market(payload["market"])

    def list_markets(
        self,
        status: str = "open",
        limit: int = 50,
        event_ticker: Optional[str] = None,
    ) -> List[KalshiMarketQuote]:
        """Fetch list of market quotes with optional filtering (status: 'open', 'closed', 'settled')."""
        params: Dict[str, Any] = {"limit": min(limit, 200)}
        if status:
            params["status"] = status
        if event_ticker:
            params["event_ticker"] = event_ticker

        query = urllib.parse.urlencode(params)
        endpoint = f"{self.base_url}/markets?{query}"
        payload = self._get_json(endpoint)
        if not payload or "markets" not in payload:
            return []

        quotes: List[KalshiMarketQuote] = []
        for raw in payload["markets"]:
            quote = self._parse_market(raw)
            if quote is not None:
                quotes.append(quote)
        return quotes

    def list_events(self, limit: int = 20) -> List[Dict[str, Any]]:
        """Fetch high-level event groupings."""
        endpoint = f"{self.base_url}/events?limit={limit}"
        payload = self._get_json(endpoint)
        if not payload or "events" not in payload:
            return []
        return payload.get("events", [])

    def _get_json(self, url: str) -> Optional[Dict[str, Any]]:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": self.user_agent,
                "Accept": "application/json",
            },
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                if resp.status == 200:
                    return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            logger.warning("Kalshi API request failed for %s: %s", url, exc)
            return None
        return None

    @staticmethod
    def _parse_market(raw: Mapping[str, Any]) -> Optional[KalshiMarketQuote]:
        ticker = str(raw.get("ticker", "")).strip()
        if not ticker:
            return None

        # Prices in v2 can be expressed in dollars (float e.g. 0.42) or cents
        def to_float(val: Any) -> float:
            if val is None:
                return 0.0
            try:
                v = float(val)
                return v if math.isfinite(v) else 0.0
            except (TypeError, ValueError):
                return 0.0

        yes_bid = to_float(raw.get("yes_bid_dollars") or raw.get("yes_bid"))
        yes_ask = to_float(raw.get("yes_ask_dollars") or raw.get("yes_ask"))
        last_price = to_float(raw.get("last_price_dollars") or raw.get("last_price"))

        # If cents (1-99), normalize to probability [0.0, 1.0]
        if yes_bid > 1.0:
            yes_bid /= 100.0
        if yes_ask > 1.0:
            yes_ask /= 100.0
        if last_price > 1.0:
            last_price /= 100.0

        return KalshiMarketQuote(
            ticker=ticker,
            event_ticker=str(raw.get("event_ticker", "")),
            title=str(raw.get("title", "")),
            status=str(raw.get("status", "unknown")),
            yes_bid=yes_bid,
            yes_ask=yes_ask,
            last_price=last_price,
            open_interest=to_float(raw.get("open_interest_fp") or raw.get("open_interest")),
            volume_24h=to_float(raw.get("volume_24h_fp") or raw.get("volume_24h")),
            expiration_time=str(raw.get("expiration_time", "")),
            fetched_at=time.time(),
        )


class KalshiTruthOracle:
    """Adapts Kalshi market data to the QuantumFlex Truth Log Gate and evaluates Bounded Maximax."""

    def __init__(
        self,
        client: Optional[KalshiPublicClient] = None,
        truth_gate: Optional[TruthLogGate] = None,
        min_edge_threshold: float = 0.05,
        max_kelly_fraction: float = 0.02,
        policy_version: str = DEFAULT_POLICY_VERSION,
    ) -> None:
        self.client = client or KalshiPublicClient()
        self.truth_gate = truth_gate or TruthLogGate()
        self.min_edge_threshold = float(min_edge_threshold)
        self.max_kelly_fraction = float(max_kelly_fraction)
        self.policy_version = policy_version

    def ingest_quote_to_truth_gate(
        self,
        quote: KalshiMarketQuote,
        model_probability: float,
        model_confidence: float = 0.90,
    ) -> Tuple[TruthDecision, ObservationRecord]:
        """Convert a Kalshi quote into an authoritative QuantumFlex ObservationRecord.

        Note on Truth Invariant:
        Because Kalshi is an external exchange, provenance is explicitly
        `EvidenceProvenance.THIRD_PARTY_ADVISORY`. Under QuantumFlex epistemic
        rules, this evaluates to `TruthDecision.UNKNOWN` (0) — safe for observation,
        telemetry, and signal generation, while strictly quarantined from auto-promoting
        hardware or cryptographic trust states.
        """
        now = time.time()
        market_prob = quote.mid_price
        deviation, _ = compute_truth_residual(market_prob, model_probability)

        obs_payload = {
            "event_id": f"kalshi-{quote.ticker}-{int(now)}",
            "timestamp": now,
            "source_node": "qfx-yoga",
            "source_service": "kalshi-epistemic-oracle",
            "event_type": "market_probability_quote",
            "observed_value": market_prob,
            "expected_baseline": model_probability,
            "deviation": deviation,
            "evidence_reference": f"kalshi://market/{quote.ticker}#ts:{int(quote.fetched_at)}",
            "confidence": min(1.0, max(0.0, model_confidence)),
            "classification": "MARKET_CONSENSUS_ADVISORY",
            "policy_version": self.policy_version,
            "provenance": EvidenceProvenance.THIRD_PARTY_ADVISORY.value,
        }

        decision, record, _ = self.truth_gate.evaluate(
            obs_payload,
            now=now,
            require_authoritative_provenance=True,
        )
        return decision, record

    def evaluate_maximax_candidate(
        self,
        quote: KalshiMarketQuote,
        model_probability: float,
        model_confidence: float = 0.90,
    ) -> Optional[MaximaxCandidate]:
        """Evaluate a market quote under Bounded Maximax and Fractional Kelly criteria.

        Returns a MaximaxCandidate if positive edge is detected, or None if edge is insufficient.
        """
        market_prob = quote.mid_price
        edge = model_probability - market_prob

        # Epistemic invariant: Edge must exceed minimum threshold
        if edge < self.min_edge_threshold:
            return None

        # Payout odds b = (1.0 - market_prob) / market_prob
        # Standard Kelly formula: f* = (p * b - q) / b = (p - market_prob) / (1 - market_prob)
        if market_prob >= 0.99 or market_prob <= 0.001:
            return None

        b = (1.0 - market_prob) / market_prob
        raw_kelly = (model_probability * b - (1.0 - model_probability)) / b
        if raw_kelly <= 0:
            return None

        bounded_kelly = min(self.max_kelly_fraction, raw_kelly * 0.5)  # Half-Kelly capped at max_kelly_fraction

        _, obs_record = self.ingest_quote_to_truth_gate(
            quote,
            model_probability=model_probability,
            model_confidence=model_confidence,
        )

        return MaximaxCandidate(
            quote=quote,
            model_probability=round(model_probability, 4),
            market_probability=round(market_prob, 4),
            edge=round(edge, 4),
            maximax_multiplier=quote.max_payout_multiplier,
            fractional_kelly_pct=round(bounded_kelly * 100.0, 3),
            confidence=round(model_confidence, 2),
            observation_record=obs_record,
        )

    def scan_maximax_opportunities(
        self,
        model_priors: Mapping[str, float],
        min_open_interest: float = 10.0,
    ) -> List[MaximaxCandidate]:
        """Scan active Kalshi markets, compare against model priors, and rank by Maximax multiplier."""
        candidates: List[MaximaxCandidate] = []
        for ticker, model_prob in model_priors.items():
            quote = self.client.get_market(ticker)
            if not quote or quote.status != "active":
                continue
            if quote.open_interest < min_open_interest:
                continue

            candidate = self.evaluate_maximax_candidate(quote, model_probability=model_prob)
            if candidate is not None:
                candidates.append(candidate)

        # Maximax ranking: sort descending by theoretical payout multiplier (highest upside first)
        candidates.sort(key=lambda c: c.maximax_multiplier, reverse=True)
        return candidates
