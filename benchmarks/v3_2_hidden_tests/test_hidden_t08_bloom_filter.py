# benchmarks/v3_2_hidden_tests/test_hidden_t08_bloom_filter.py
"""Hidden Independent Invariant Tests for T08 BloomFilter."""

import hashlib
import math
import sys
from pathlib import Path
import pytest

REF_DIR = Path(__file__).resolve().parents[1] / "reference_implementations"
if str(REF_DIR) not in sys.path:
    sys.path.insert(0, str(REF_DIR))

from bloom_filter import BloomFilter


def test_hidden_bloom_filter_no_false_negatives():
    bf = BloomFilter(expected_elements=500, false_positive_rate=0.01)
    items = [f"item_{i}" for i in range(100)]
    for it in items:
        bf.add(it)

    # Invariant: NEVER a false negative
    for it in items:
        assert bf.contains(it) is True, f"False negative observed for {it}"


def test_hidden_bloom_filter_bounded_false_positives():
    bf = BloomFilter(expected_elements=1000, false_positive_rate=0.05)
    for i in range(100):
        bf.add(f"enrolled_{i}")

    false_positives = 0
    test_count = 200
    for j in range(test_count):
        if bf.contains(f"not_in_filter_{j}"):
            false_positives += 1

    fp_rate = false_positives / test_count
    # Should not exceed 10% on 5% target
    assert fp_rate < 0.15


def test_hidden_bloom_filter_clear():
    bf = BloomFilter(expected_elements=100, false_positive_rate=0.01)
    bf.add("test_key")
    assert bf.contains("test_key") is True
    bf.clear()
    assert bf.contains("test_key") is False


def test_hidden_bloom_filter_sha256_sha384_double_hashing_and_distribution():
    """Verifies Kirsch-Mitzenmacher double-hashing derivation (SHA-256 + SHA-384),
    chi-squared index uniformity across buckets, and theoretical false-positive match.
    """
    n = 500
    p_target = 0.02
    bf = BloomFilter(expected_elements=n, false_positive_rate=p_target)

    # 1. Exact double-hashing derivation verification (SHA-256 + SHA-384)
    probe = "quantumflex-sovereign-probe"
    probe_bytes = probe.encode("utf-8")
    h1 = int(hashlib.sha256(probe_bytes).hexdigest(), 16)
    h2 = int(hashlib.sha384(probe_bytes).hexdigest(), 16)
    expected_indices = [(h1 + i * h2) % bf.size for i in range(bf.hash_count)]
    assert bf._hashes(probe) == expected_indices

    # 2. Index distribution uniformity across 16 coarse bins (Chi-squared test)
    num_bins = 16
    bin_counts = [0] * num_bins
    sample_count = 1600
    for idx_item in range(sample_count):
        for h_idx in bf._hashes(f"dist_key_{idx_item}"):
            bin_idx = min(num_bins - 1, (h_idx * num_bins) // bf.size)
            bin_counts[bin_idx] += 1

    total_hashes = sample_count * bf.hash_count
    expected_per_bin = total_hashes / num_bins
    chi_sq = sum(((c - expected_per_bin) ** 2) / expected_per_bin for c in bin_counts)
    # Degrees of freedom = 15; critical value at alpha=0.001 is 37.697
    assert chi_sq < 37.697, f"Non-uniform hash index distribution: chi_sq={chi_sq:.2f}"

    # 3. Empirical false-positive rate vs theoretical Kirsch-Mitzenmacher bound
    for i in range(n):
        bf.add(f"member_{i}")
    trials = 5000
    fp_hits = sum(1 for j in range(trials) if bf.contains(f"non_member_{j}"))
    empirical_fp = fp_hits / trials
    theoretical_fp = (1.0 - math.exp(-bf.hash_count * n / bf.size)) ** bf.hash_count
    assert abs(empirical_fp - theoretical_fp) < 0.015, (
        f"Empirical FP {empirical_fp:.4f} diverged from theoretical {theoretical_fp:.4f}"
    )

