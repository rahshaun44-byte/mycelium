"""v3.6.6 Task A probe: where does the unchanged repair draft come from?

Rebuilds the exact attempt-1 repair prompt the pipeline sent in the 10:04 diagfix rerun
(logs/v3_6_5_smoke/diagfix_rerun_20261121T1004/drafts/), from the saved attempt-0 draft, its
saved public-test output and public tests, the task directive and the deterministic spec
contract. It then calls Ollama /api/generate directly with the same model and options
(qwen2.5-coder:7b, T 0.4, seed 1043) and keeps the RAW reply, which the pipeline never stores.

It separates the candidate causes:
  1. the model returns unchanged code          -> every fenced block in the reply equals attempt 0
  2. the parser keeps the wrong block          -> some block differs, but the first one equals attempt 0
  3. write-back restores the old file          -> already excluded: the recorder saves the parsed draft
                                                  before the worktree write, and it was identical
  4. the directive encourages preservation     -> read the prompt (saved as prompt_<task>.txt)
  5. the prompt overflows the context window   -> compare prompt_eval_count with the num_ctx in use

No pipeline code is changed and nothing is written outside this directory.
usage: python repair_probe.py [num_ctx]   (omit to use the server default, OLLAMA_CONTEXT_LENGTH)
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path("/home/quant/mycelium")
sys.path.insert(0, str(ROOT))
OUT = Path(__file__).resolve().parent
DRAFTS = ROOT / "logs/v3_6_5_smoke/diagfix_rerun_20261121T1004/drafts"

from mcp_layer.autonomous_swe_pipeline import AutonomousSWEPipeline  # noqa: E402
from mcp_layer.providers.autonomous_failure_recovery import AutonomousFailureRecoveryEngine  # noqa: E402
from mcp_layer.providers.qa_test_architect import QATestArchitect  # noqa: E402
from scripts.benchmark_v3_4_three_run_certification import BENCHMARK_TASKS  # noqa: E402

TASKS = {"MerkleTree": "exp_c_diverse_verifier-r1-bench-t05-merkle-tree",
         "IntervalSet": "exp_c_diverse_verifier-r1-bench-t06-interval-set"}


def sha(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def fenced_blocks(raw: str) -> list[str]:
    parts = raw.split("```")
    out = []
    for i in range(1, len(parts), 2):
        lines = parts[i].splitlines()
        if lines and lines[0].strip().lower() in ("python", "py", ""):
            lines = lines[1:]
        out.append("\n".join(lines).strip())
    return out


def probe(component: str, num_ctx: int | None) -> dict:
    task = next(t for t in BENCHMARK_TASKS if t.component_name == component)
    d = DRAFTS / TASKS[component]
    attempt0 = (d / "attempt_0_initial.py").read_text(encoding="utf-8")
    attempt1 = (d / "attempt_1_repair.py").read_text(encoding="utf-8")
    events = [json.loads(l) for l in (d / "attempts.jsonl").read_text().splitlines()]
    test_out = next(e for e in events if e["event"] == "public_tests" and e["attempt"] == 0)["output_tail"].strip()
    tests = (d / "public_tests_at_attempt_0.py").read_text(encoding="utf-8")

    module = Path(task.target_file_rel).stem
    contract = QATestArchitect().extract_specification_contract(
        directive=task.directive, component_name=component, module_name=module)
    rec = AutonomousFailureRecoveryEngine().build_recovery_directive(
        task_id=TASKS[component], attempt=1, directive=task.directive, contract=contract,
        code_text=attempt0, failure_output=test_out, failure_stage="public_test")
    prompt = f"{rec.developer_repair_prompt}\n\nPUBLIC TESTS THAT MUST PASS:\n```python\n{tests}\n```"
    tag = f"{component}_ctx{num_ctx or 'default'}"
    (OUT / f"prompt_{component}.txt").write_text(prompt, encoding="utf-8")

    options = {"temperature": 0.4, "seed": 1043}
    if num_ctx:
        options["num_ctx"] = num_ctx
    body = json.dumps({"model": "qwen2.5-coder:7b", "prompt": prompt, "stream": False, "options": options}).encode()
    t0 = time.monotonic()
    req = urllib.request.Request("http://127.0.0.1:11434/api/generate", data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        resp = json.load(r)
    raw = resp.get("response", "")
    (OUT / f"raw_reply_{tag}.txt").write_text(raw, encoding="utf-8")

    blocks = fenced_blocks(raw)
    parsed = AutonomousSWEPipeline._clean_code_snippet(None, raw)  # the pipeline's own extractor
    return {
        "task": component, "num_ctx_sent": num_ctx, "options": options,
        "latency_s": round(time.monotonic() - t0, 1),
        "prompt_chars": len(prompt),
        "prompt_eval_count": resp.get("prompt_eval_count"),
        "eval_count": resp.get("eval_count"),
        "fenced_blocks": len(blocks),
        "block_equals_attempt0": [b == attempt0 for b in blocks],
        "parsed_equals_attempt0": parsed == attempt0,
        "parsed_equals_saved_attempt1": parsed == attempt1,
        "saved_attempt1_equals_attempt0": attempt1 == attempt0,
        "parsed_sha256": sha(parsed)[:12], "attempt0_sha256": sha(attempt0)[:12],
        "reply_prefix": raw[:300],
    }


def main() -> int:
    num_ctx = int(sys.argv[1]) if len(sys.argv) > 1 else None
    results = [probe(c, num_ctx) for c in TASKS]
    path = OUT / f"probe_ctx{num_ctx or 'default'}.json"
    path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
