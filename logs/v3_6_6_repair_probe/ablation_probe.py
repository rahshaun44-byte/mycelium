"""v3.6.6 Task A ablation: does the wrong diagnosis cause the unchanged repair?

The same attempt-1 repair prompt as repair_probe.py, with the same model, T 0.4 and seed 1043,
in two variants:
  A  "as_sent":      the exact prompt (diagnosis [TYPE_MISMATCH_RETURN_CONTAINER] plus its
                     "verify container types" remediation)
  B  "no_diagnosis": the identical prompt with only the FAILURE DIAGNOSIS and REQUIRED
                     REMEDIATION ACTIONS sections removed; spec, contract, full failure output,
                     current code and public tests are untouched
For each reply: changed vs attempt 0, similarity, then the public tests (the saved suite) and
the hidden tests, run as the harness runs them. Evaluation only; no pipeline code is changed.
"""
from __future__ import annotations

import difflib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import repair_probe as rp  # noqa: E402

HIDDEN = {"MerkleTree": ("merkle_tree", rp.ROOT / "benchmarks/v3_2_hidden_tests/test_hidden_t05_merkle_tree.py"),
          "IntervalSet": ("interval_set", rp.ROOT / "benchmarks/v3_2_hidden_tests/test_hidden_t06_interval_set.py")}
DIAG_RE = re.compile(r"FAILURE DIAGNOSIS \(public_test\):\n.*?\n\nREQUIRED REMEDIATION ACTIONS:\n.*?\n\n", re.S)


def run_pytest(module: str, code: str, test_file: Path | None = None, test_code: str | None = None) -> dict:
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "src"
        src.mkdir()
        (src / f"{module}.py").write_text(code, encoding="utf-8")
        if test_code is not None:
            test_file = Path(td) / f"test_public_{module}.py"
            test_file.write_text(test_code, encoding="utf-8")
        env = dict(os.environ, PYTHONPATH=str(src))
        res = subprocess.run([str(rp.ROOT / "venv/bin/pytest"), str(test_file), "-v", "-p", "no:cacheprovider"],
                             cwd=td, env=env, capture_output=True, text=True, timeout=60)
    return {"all_passed": res.returncode == 0,
            "passed": sum(" PASSED" in l for l in res.stdout.splitlines()),
            "failed": sum((" FAILED" in l or " ERROR" in l) for l in res.stdout.splitlines())}


def generate(prompt: str) -> tuple[str, dict]:
    body = json.dumps({"model": "qwen2.5-coder:7b", "prompt": prompt, "stream": False,
                       "options": {"temperature": 0.4, "seed": 1043}}).encode()
    req = urllib.request.Request("http://127.0.0.1:11434/api/generate", data=body,
                                 headers={"Content-Type": "application/json"})
    t0 = time.monotonic()
    with urllib.request.urlopen(req, timeout=600) as r:
        resp = json.load(r)
    return resp.get("response", ""), {"latency_s": round(time.monotonic() - t0, 1),
                                      "prompt_eval_count": resp.get("prompt_eval_count"),
                                      "eval_count": resp.get("eval_count")}


def main() -> int:
    results = []
    for component, task_dir in rp.TASKS.items():
        d = rp.DRAFTS / task_dir
        attempt0 = (d / "attempt_0_initial.py").read_text(encoding="utf-8")
        tests = (d / "public_tests_at_attempt_0.py").read_text(encoding="utf-8")
        # public tests import via `from <module> import ...` after a sys.path header; run them with src on PYTHONPATH
        prompt_a = (HERE / f"prompt_{component}.txt").read_text(encoding="utf-8")
        prompt_b, n = DIAG_RE.subn("", prompt_a)
        assert n == 1, (component, n)
        (HERE / f"prompt_{component}_no_diagnosis.txt").write_text(prompt_b, encoding="utf-8")
        module, hidden = HIDDEN[component]
        for variant, prompt in (("as_sent", prompt_a), ("no_diagnosis", prompt_b)):
            raw, meta = generate(prompt)
            (HERE / f"raw_reply_{component}_{variant}.txt").write_text(raw, encoding="utf-8")
            code = rp.AutonomousSWEPipeline._clean_code_snippet(None, raw)
            (HERE / f"reply_{component}_{variant}.py").write_text(code, encoding="utf-8")
            results.append({
                "task": component, "variant": variant, **meta,
                "changed_vs_attempt0": code != attempt0,
                "text_sim_attempt0": round(difflib.SequenceMatcher(None, attempt0.splitlines(), code.splitlines(),
                                                                   autojunk=False).ratio(), 3),
                "public": run_pytest(module, code, test_code=tests),
                "hidden": run_pytest(module, code, test_file=hidden),
            })
            print(json.dumps(results[-1]), flush=True)
    (HERE / "ablation_results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
