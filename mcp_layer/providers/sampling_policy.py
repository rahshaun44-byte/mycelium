"""v3.6.5 role-split sampling policy.

v3.6.4 showed that one fixed seed with the Developer at 0.2 makes every rework attempt, and
every benchmark run, fail the same way: PrefixTrie, RingBuffer and IntervalSet failed the same
public-test line in all nine rework attempts across three runs.

The split:
- Judges (QA test generation, Oracle Auditor, Independent Verifier) stay reproducible:
  temperature 0.0 and the fixed base seed.
- The Developer explores: a seed unique to each (run, attempt) and a temperature that rises
  on rework (0.2 -> 0.4 -> 0.6, then held at 0.6).
- A draft whose tests fail the same way twice in a row is dropped and rewritten from scratch.
"""
from __future__ import annotations

import os
import re
from typing import Optional, Tuple

JUDGE_TEMPERATURE = 0.0
DEVELOPER_TEMPERATURES: Tuple[float, ...] = (0.2, 0.4, 0.6)
DEFAULT_BASE_SEED = 0
# Spacing between runs; must exceed the number of attempts per task so that
# (run, attempt) pairs never collide.
RUN_SEED_STRIDE = 1000

_RUN_INDEX_RE = re.compile(r"-r(\d+)-")


def base_seed() -> int:
    """The fixed campaign seed (QF_OLLAMA_SEED), or DEFAULT_BASE_SEED when unset."""
    raw = os.environ.get("QF_OLLAMA_SEED", "").strip()
    if not raw:
        return DEFAULT_BASE_SEED
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"QF_OLLAMA_SEED must be an integer, got {raw!r}") from exc


def judge_seed() -> int:
    return base_seed()


def developer_temperature(attempt: int) -> float:
    """attempt 0 is the initial implementation; attempt k is rework k."""
    if attempt < 0:
        raise ValueError("attempt must be >= 0")
    return DEVELOPER_TEMPERATURES[min(attempt, len(DEVELOPER_TEMPERATURES) - 1)]


def developer_seed(run_index: int, attempt: int, *, base: Optional[int] = None) -> int:
    """A seed unique to each (run, attempt) pair, derived from the fixed base seed."""
    if run_index < 0 or attempt < 0:
        raise ValueError("run_index and attempt must be >= 0")
    if attempt >= RUN_SEED_STRIDE:
        raise ValueError(f"attempt must be < {RUN_SEED_STRIDE}")
    return (base_seed() if base is None else base) + RUN_SEED_STRIDE * run_index + attempt


def run_index_from_task_id(task_id: str) -> int:
    """Benchmark task ids carry the run as `-r<N>-`; anything else is run 0."""
    m = _RUN_INDEX_RE.search(task_id or "")
    return int(m.group(1)) if m else 0


_FAILED_LINE_RE = re.compile(r"^FAILED (\S+)(?: - (\w+))?", re.MULTILINE)

FailureSignature = Tuple[Tuple[str, str], ...]


def failure_signature(test_output: str) -> FailureSignature:
    """Which tests failed and with what exception type, from pytest's short summary.

    Two attempts with the same signature failed the same way. A line number in the code cannot
    serve here: every edit moves it, and before v3.6.5 the diagnosed "implementation" line was
    in fact the failing test's line.
    """
    return tuple(sorted({(node, exc or "") for node, exc in _FAILED_LINE_RE.findall(test_output or "")}))


def is_repeated_failure(previous: Optional[FailureSignature], current: FailureSignature) -> bool:
    """True when two consecutive attempts failed the same tests the same way (a stuck draft).
    An empty signature (no pytest summary to read) is never treated as a repeat."""
    return bool(current) and previous == current


def describe_signature(sig: FailureSignature, limit: int = 3) -> str:
    parts = [f"{node.rsplit('::', 1)[-1]} ({exc})" if exc else node.rsplit("::", 1)[-1] for node, exc in sig]
    if len(parts) > limit:
        parts = parts[:limit] + [f"+{len(sig) - limit} more"]
    return ", ".join(parts) or "unknown failure"
