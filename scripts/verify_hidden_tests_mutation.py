# scripts/verify_hidden_tests_mutation.py
"""
Mutation Testing Harness for QuantumFlex Hidden Test Suites.
=============================================================
Validates that each hidden test suite reliably detects deliberate mutations (defects)
in the reference implementations. A hidden suite that cannot detect meaningful mutations
is not certified as an independent verification gate.
"""

from __future__ import annotations

import copy
import hashlib
import importlib
import os
import sys
import tempfile
from pathlib import Path
from typing import Callable, Dict, List, NamedTuple, Tuple
import pytest

WORKSPACE_ROOT = Path("/home/quant/mycelium").resolve()
sys.path.insert(0, str(WORKSPACE_ROOT))

REF_DIR = WORKSPACE_ROOT / "benchmarks" / "reference_implementations"
HIDDEN_TESTS_DIR = WORKSPACE_ROOT / "benchmarks" / "v3_2_hidden_tests"


class Mutation(NamedTuple):
    mutation_id: str
    target_module: str
    description: str
    mutator_code: str  # Replacement python file content with seeded bug
    hidden_test_file: str


# Author mutations for reference components
MUTATIONS: List[Mutation] = [
    Mutation(
        mutation_id="MUT_T01_01",
        target_module="lru_cache.py",
        description="LRU Cache fails to evict on capacity overflow (size check disabled)",
        mutator_code=(REF_DIR / "lru_cache.py").read_text().replace(
            "if len(self._cache) >= self.capacity:", "if False:"
        ),
        hidden_test_file="test_hidden_t01_lru_cache.py",
    ),
    Mutation(
        mutation_id="MUT_T01_02",
        target_module="lru_cache.py",
        description="LRU Cache get() does not promote key to most recently used",
        mutator_code=(REF_DIR / "lru_cache.py").read_text().replace(
            "self._remove(node)\n        self._add_to_front(node)", "pass"
        ),
        hidden_test_file="test_hidden_t01_lru_cache.py",
    ),
    Mutation(
        mutation_id="MUT_T02_01",
        target_module="token_bucket_limiter.py",
        description="TokenBucketRateLimiter refills infinitely past capacity",
        mutator_code=(REF_DIR / "token_bucket_limiter.py").read_text().replace(
            "min(self.capacity, self.tokens + elapsed * self.fill_rate)",
            "self.tokens + elapsed * self.fill_rate",
        ),
        hidden_test_file="test_hidden_t02_rate_limiter.py",
    ),
    Mutation(
        mutation_id="MUT_T02_02",
        target_module="token_bucket_limiter.py",
        description="TokenBucketRateLimiter acquire() always returns True without token deduction",
        mutator_code=(REF_DIR / "token_bucket_limiter.py").read_text().replace(
            "if self.tokens >= tokens:", "if True:"
        ),
        hidden_test_file="test_hidden_t02_rate_limiter.py",
    ),
    Mutation(
        mutation_id="MUT_T03_01",
        target_module="prefix_trie.py",
        description="PrefixTrie search() returns True for non-terminal prefix matches",
        mutator_code=(REF_DIR / "prefix_trie.py").read_text().replace(
            "return node.is_terminal", "return True"
        ),
        hidden_test_file="test_hidden_t03_trie.py",
    ),
    Mutation(
        mutation_id="MUT_T04_01",
        target_module="ring_buffer.py",
        description="RingBuffer pop() from empty buffer returns None instead of raising IndexError",
        mutator_code=(REF_DIR / "ring_buffer.py").read_text().replace(
            'raise IndexError("pop from empty RingBuffer")', "return None"
        ),
        hidden_test_file="test_hidden_t04_ring_buffer.py",
    ),
    Mutation(
        mutation_id="MUT_T04_02",
        target_module="ring_buffer.py",
        description="RingBuffer push(overwrite=True) fails to overwrite when full",
        mutator_code=(REF_DIR / "ring_buffer.py").read_text().replace(
            "if not overwrite:\n                return False", "return False"
        ),
        hidden_test_file="test_hidden_t04_ring_buffer.py",
    ),
    Mutation(
        mutation_id="MUT_T05_01",
        target_module="merkle_tree.py",
        description="MerkleTree verify_proof always returns True",
        mutator_code=(REF_DIR / "merkle_tree.py").read_text().replace(
            "return curr == root_hash", "return True"
        ),
        hidden_test_file="test_hidden_t05_merkle_tree.py",
    ),
    Mutation(
        mutation_id="MUT_T06_01",
        target_module="interval_set.py",
        description="IntervalSet total_length returns count of intervals instead of sum of lengths",
        mutator_code=(REF_DIR / "interval_set.py").read_text().replace(
            "sum(e - s for s, e in self._intervals)", "float(len(self._intervals))"
        ),
        hidden_test_file="test_hidden_t06_interval_set.py",
    ),
    Mutation(
        mutation_id="MUT_T07_01",
        target_module="dag_resolver.py",
        description="DAGResolver cycle detection disabled (returns partial order without raising)",
        mutator_code=(REF_DIR / "dag_resolver.py").read_text().replace(
            'raise ValueError("Cycle detected in dependency graph")', "pass"
        ),
        hidden_test_file="test_hidden_t07_dag_resolver.py",
    ),
    Mutation(
        mutation_id="MUT_T08_01",
        target_module="bloom_filter.py",
        description="BloomFilter clear() is a no-op",
        mutator_code=(REF_DIR / "bloom_filter.py").read_text().replace(
            "self.bit_array = [0] * self.size", "pass"
        ),
        hidden_test_file="test_hidden_t08_bloom_filter.py",
    ),
    Mutation(
        mutation_id="MUT_T09_01",
        target_module="state_machine.py",
        description="StateMachine trigger() ignores guard failure and transitions anyway",
        mutator_code=(REF_DIR / "state_machine.py").read_text().replace(
            "if not guard(context):\n                    return False", "pass"
        ),
        hidden_test_file="test_hidden_t09_state_machine.py",
    ),
    Mutation(
        mutation_id="MUT_T10_01",
        target_module="priority_workload_queue.py",
        description="PriorityWorkloadQueue dequeue() returns lowest priority task first (inverted)",
        mutator_code=(REF_DIR / "priority_workload_queue.py").read_text().replace(
            "heapq.heappush(self._heap, (priority, self._seq, task_id, payload))",
            "heapq.heappush(self._heap, (-priority, self._seq, task_id, payload))",
        ),
        hidden_test_file="test_hidden_t10_priority_queue.py",
    ),
]


def run_mutation_test(mut: Mutation) -> Tuple[bool, str]:
    """Runs the hidden test against the mutated implementation in an isolated directory."""
    with tempfile.TemporaryDirectory(prefix="qf_mut_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        mut_file = tmp_path / mut.target_module
        mut_file.write_text(mut.mutator_code, encoding="utf-8")

        test_file = HIDDEN_TESTS_DIR / mut.hidden_test_file
        
        # Run pytest subprocess
        import subprocess
        env = dict(os.environ)
        env["PYTHONPATH"] = str(tmp_path)
        cmd = [
            "/home/quant/mycelium/venv/bin/python3",
            "-m", "pytest",
            str(test_file),
            "-q",
        ]
        res = subprocess.run(cmd, cwd=str(tmp_path), env=env, capture_output=True, text=True)
        # Mutation is DETECTED if tests FAIL (returncode != 0)
        detected = (res.returncode != 0)
        output = (res.stdout + res.stderr)[:500]
        return detected, output


def main():
    print("=" * 80)
    print("QUANTUMFLEX v3.3 MUTATION TESTING SUITE")
    print(f"Total Candidate Mutations: {len(MUTATIONS)}")
    print("=" * 80)

    detected_count = 0
    survived_count = 0

    for idx, mut in enumerate(MUTATIONS, 1):
        detected, out = run_mutation_test(mut)
        status = "DETECTED (Pass)" if detected else "SURVIVED (Fail)"
        print(f"[{idx:02d}/{len(MUTATIONS):02d}] {mut.mutation_id} ({mut.target_module}): {status}")
        print(f"       Description: {mut.description}")
        if detected:
            detected_count += 1
        else:
            survived_count += 1
            print(f"       ERROR: Hidden suite {mut.hidden_test_file} failed to catch this defect!")

    rate = (detected_count / len(MUTATIONS)) * 100.0
    print("=" * 80)
    print(f"Mutations Introduced: {len(MUTATIONS)}")
    print(f"Mutations Detected:   {detected_count}")
    print(f"Mutations Survived:   {survived_count}")
    print(f"Mutation Score:       {rate:.1f}% (Target: 100.0%)")
    print("=" * 80)

    if detected_count != len(MUTATIONS):
        print("VERDICT: MUTATION GATE FAILED")
        sys.exit(1)
    else:
        print("VERDICT: MUTATION GATE PASSED (100% Defect Sensitivity Confirmed)")
        sys.exit(0)


if __name__ == "__main__":
    main()
