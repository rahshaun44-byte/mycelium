"""v3.6.6 controlled repair A/B: MerkleTree and IntervalSet only.

Every arm starts from the same broken draft: attempt 0 of each task in the frozen 10:04 diagfix rerun
(logs/v3_6_5_smoke/diagfix_rerun_20261121T1004/drafts/), with that draft's saved public-test output
and public tests. Model qwen2.5-coder:7b; every generation call uses T 0.4 and the same seed set
(1043, 2043, 3043), straight to Ollama /api/generate (server num_ctx 4096).

  control  the pipeline's repair prompt, as built now, with the v3.6.6 diagnoser
           (AutonomousFailureRecoveryEngine.build_recovery_directive + the public tests, the
           pipeline's exact format)
  arm_a    step 1, diagnose only: no code; JSON {failing_test, method, root_cause, fix_plan}.
           Step 2: the control prompt plus that diagnosis.
  arm_b    only the failing public test function(s), their failure lines, and the class methods
           those tests call (plus __init__); asks for a minimal targeted fix of just the methods
           that need changing, which are spliced back into the full module by AST.

Per sample: every prompt, raw reply and resulting module are saved; the module is scored by
SHA-256 vs attempt 0, normalized-text and AST-sequence similarity vs attempt 0, the public tests,
and the hidden tests run exactly as the harness runs them (evaluation only: no hidden test text is
ever shown to the model). Results go to results.json next to this file.
"""
from __future__ import annotations

import ast
import difflib
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import time
import urllib.request
from pathlib import Path

ROOT = Path("/home/quant/mycelium")
sys.path.insert(0, str(ROOT))
OUT = Path(__file__).resolve().parent
SRC = ROOT / "logs/v3_6_5_smoke/diagfix_rerun_20261121T1004/drafts"

from mcp_layer.autonomous_swe_pipeline import AutonomousSWEPipeline  # noqa: E402
from mcp_layer.providers.autonomous_failure_recovery import AutonomousFailureRecoveryEngine  # noqa: E402
from mcp_layer.providers.qa_test_architect import QATestArchitect  # noqa: E402
from mcp_layer.providers.sampling_policy import failure_signature  # noqa: E402
from scripts.benchmark_v3_4_three_run_certification import BENCHMARK_TASKS  # noqa: E402

MODEL = "qwen2.5-coder:7b"
TEMPERATURE = 0.4
SEEDS = (1043, 2043, 3043)
NUM_CTX = 4096  # OLLAMA_CONTEXT_LENGTH on the live service; recorded, not sent
TASKS = {
    "MerkleTree": ("exp_c_diverse_verifier-r1-bench-t05-merkle-tree", "merkle_tree",
                   ROOT / "benchmarks/v3_2_hidden_tests/test_hidden_t05_merkle_tree.py"),
    "IntervalSet": ("exp_c_diverse_verifier-r1-bench-t06-interval-set", "interval_set",
                    ROOT / "benchmarks/v3_2_hidden_tests/test_hidden_t06_interval_set.py"),
}


# ── helpers ──────────────────────────────────────────────────────────────────────
def sha(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def norm_lines(src: str) -> list[str]:
    return [l.strip() for l in src.splitlines() if l.strip() and not l.strip().startswith("#")]


def ast_seq(src: str):
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return None
    out: list[str] = []

    def visit(n):
        out.append(type(n).__name__)
        for c in ast.iter_child_nodes(n):
            visit(c)
    visit(tree)
    return out


def ratio(a, b):
    if a is None or b is None:
        return None
    return round(difflib.SequenceMatcher(None, a, b, autojunk=False).ratio(), 3)


def generate(prompt: str, seed: int) -> tuple[str, dict]:
    body = json.dumps({"model": MODEL, "prompt": prompt, "stream": False,
                       "options": {"temperature": TEMPERATURE, "seed": seed}}).encode()
    req = urllib.request.Request("http://127.0.0.1:11434/api/generate", data=body,
                                 headers={"Content-Type": "application/json"})
    t0 = time.monotonic()
    with urllib.request.urlopen(req, timeout=900) as r:
        resp = json.load(r)
    pe, ev = resp.get("prompt_eval_count") or 0, resp.get("eval_count") or 0
    return resp.get("response", ""), {"latency_s": round(time.monotonic() - t0, 1), "prompt_eval_count": pe,
                                      "eval_count": ev, "context_full": pe + ev >= NUM_CTX}


def extract_code(raw: str) -> str:
    return AutonomousSWEPipeline._clean_code_snippet(None, raw)  # the pipeline's own extractor


def extract_block_keep_indent(raw: str) -> str:
    """Arm B replies are bare methods indented as class members. The pipeline's extractor .strip()s the
    block, which removes the FIRST line's indentation only and leaves the rest indented, so the methods
    no longer parse. Keep the block's indentation; splice_methods dedents it uniformly."""
    if "```" not in raw:
        return raw
    parts = raw.split("```")
    lines = parts[1].splitlines()
    if lines and lines[0].strip().lower() in ("python", "py", ""):
        lines = lines[1:]
    return "\n".join(lines).rstrip()


def run_pytest(module: str, code: str, *, test_file: Path | None = None, test_code: str | None = None) -> dict:
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "src"
        src.mkdir()
        (src / f"{module}.py").write_text(code, encoding="utf-8")
        if test_code is not None:
            test_file = Path(td) / f"test_public_{module}.py"
            test_file.write_text(test_code, encoding="utf-8")
        env = dict(os.environ, PYTHONPATH=str(src))
        res = subprocess.run([str(ROOT / "venv/bin/pytest"), str(test_file), "-v", "-p", "no:cacheprovider"],
                             cwd=td, env=env, capture_output=True, text=True, timeout=60)
    lines = res.stdout.splitlines()
    return {"all_passed": res.returncode == 0, "passed": sum(" PASSED" in l for l in lines),
            "failed": sum((" FAILED" in l or " ERROR" in l) for l in lines),
            "signature": [list(x) for x in failure_signature(res.stdout)]}


# ── arm B: failing tests + relevant methods, AST splice ───────────────────────────
def failing_test_names(test_output: str) -> list[str]:
    return sorted({node.rsplit("::", 1)[-1] for node, _ in failure_signature(test_output)})


def function_source(src: str, name: str) -> str | None:
    tree = ast.parse(src)
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name:
            return "\n".join(src.splitlines()[n.lineno - 1 - len(n.decorator_list): n.end_lineno])
    return None


def class_methods(src: str, class_name: str) -> dict[str, ast.FunctionDef]:
    tree = ast.parse(src)
    for n in tree.body:
        if isinstance(n, ast.ClassDef) and n.name == class_name:
            return {m.name: m for m in n.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))}
    return {}


def methods_called(test_src: str, names: list[str], available: set[str]) -> list[str]:
    tree = ast.parse(test_src)
    called: list[str] = []
    for fn in (n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names):
        for n in ast.walk(fn):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in available:
                if n.func.attr not in called:
                    called.append(n.func.attr)
    return called


def failure_lines(test_output: str, names: list[str]) -> str:
    """The traceback block of each named failing test (the pytest section between its header and the next)."""
    blocks, current, keep = [], [], False
    for line in test_output.splitlines():
        m = re.match(r"^_{3,} (\S+) _{3,}$", line)
        if m or line.startswith("=") and current:
            if keep and current:
                blocks.append("\n".join(current))
            current, keep = [line], bool(m and m.group(1) in names)
            continue
        current.append(line)
    if keep and current:
        blocks.append("\n".join(current))
    return "\n\n".join(blocks)


def splice_methods(module_src: str, class_name: str, reply_code: str) -> tuple[str, list[str], str | None]:
    """Replace (or append) class methods with the reply's function definitions. Returns
    (new_source, replaced_or_added_names, error)."""
    try:
        reply_tree = ast.parse(textwrap.dedent(reply_code))
    except SyntaxError as exc:
        return module_src, [], f"reply_syntax_error: {exc}"
    new_funcs: dict[str, str] = {}
    reply_src = textwrap.dedent(reply_code)
    for n in ast.walk(reply_tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.col_offset in (0, 4):
            text = "\n".join(reply_src.splitlines()[n.lineno - 1 - len(n.decorator_list): n.end_lineno])
            new_funcs.setdefault(n.name, textwrap.dedent(text))
    if not new_funcs:
        return module_src, [], "reply_has_no_function"
    lines = module_src.splitlines()
    methods = class_methods(module_src, class_name)
    if not methods:
        return module_src, [], "class_not_found"
    indent = " " * methods[next(iter(methods))].col_offset
    edits = []
    for name, text in new_funcs.items():
        body = textwrap.indent(text, indent)
        if name in methods:
            m = methods[name]
            edits.append((m.lineno - 1 - len(m.decorator_list), m.end_lineno, body))
    for start, end, body in sorted(edits, reverse=True):
        lines[start:end] = body.splitlines()
    added = [n for n in new_funcs if n not in methods]
    if added:  # new helpers go at the end of the class
        cls_end = max(m.end_lineno for m in class_methods("\n".join(lines), class_name).values())
        for name in reversed(added):
            lines[cls_end:cls_end] = [""] + textwrap.indent(new_funcs[name], indent).splitlines()
    return "\n".join(lines) + "\n", sorted(new_funcs), None


# ── prompts ──────────────────────────────────────────────────────────────────────
def control_prompt(task, contract, attempt0: str, test_out: str, tests: str) -> str:
    rec = AutonomousFailureRecoveryEngine().build_recovery_directive(
        task_id=TASKS[task.component_name][0], attempt=1, directive=task.directive, contract=contract,
        code_text=attempt0, failure_output=test_out, failure_stage="public_test")
    return f"{rec.developer_repair_prompt}\n\nPUBLIC TESTS THAT MUST PASS:\n```python\n{tests}\n```", rec.root_cause_codes


def diagnose_prompt(task, attempt0: str, test_out: str, tests: str) -> str:
    return (
        f"You are reviewing a failing Python implementation of `{task.component_name}`. Do NOT write any code.\n\n"
        f"SPECIFICATION:\n{task.directive}\n\n"
        f"IMPLEMENTATION:\n```python\n{attempt0}\n```\n\n"
        f"PUBLIC TESTS:\n```python\n{tests}\n```\n\n"
        f"FAILURE OUTPUT:\n{test_out[-2000:]}\n\n"
        "Find the defect. Trace the failing test's calls through the implementation and compare the actual value "
        "with the expected value. Respond with ONLY a JSON object with these keys:\n"
        '{"failing_test": "<name>", "method": "<the method that contains the defect>", '
        '"root_cause": "<what the code does wrong and why it produces the observed value>", '
        '"fix_plan": "<the concrete change to make>"}'
    )


def arm_b_prompt(task, attempt0: str, test_out: str, tests: str) -> tuple[str, dict]:
    names = failing_test_names(test_out)
    methods = class_methods(attempt0, task.component_name)
    called = methods_called(tests, names, set(methods))
    shown = (["__init__"] if "__init__" in methods else []) + [m for m in called if m != "__init__"]
    test_src = "\n\n".join(function_source(tests, n) or "" for n in names)
    method_src = "\n\n".join(function_source(attempt0, m) or "" for m in shown)
    prompt = (
        f"A method of the Python class `{task.component_name}` is wrong. Make a minimal, targeted fix.\n\n"
        f"SPECIFICATION:\n{task.directive}\n\n"
        f"FAILING TEST(S):\n```python\n{test_src}\n```\n\n"
        f"FAILURE:\n{failure_lines(test_out, names)[-2000:]}\n\n"
        f"RELEVANT METHODS OF `{task.component_name}` (the methods these tests call, plus __init__):\n"
        f"```python\n{method_src}\n```\n\n"
        "Find the defect, then return ONLY the corrected versions of the method(s) that need to change, as complete "
        "`def` blocks, in a single ```python ... ``` fence. Keep every method name and signature unchanged and do not "
        "return methods that need no change."
    )
    return prompt, {"failing_tests": names, "methods_shown": shown}


# ── run ──────────────────────────────────────────────────────────────────────────
def score(module: str, hidden: Path, attempt0: str, code: str, tests: str) -> dict:
    return {
        "sha256": sha(code)[:12], "changed_vs_attempt0": sha(code) != sha(attempt0),
        "text_sim_attempt0": ratio(norm_lines(attempt0), norm_lines(code)),
        "ast_sim_attempt0": ratio(ast_seq(attempt0), ast_seq(code)),
        "parses": ast_seq(code) is not None,
        "public": run_pytest(module, code, test_code=tests),
        "hidden": run_pytest(module, code, test_file=hidden),
    }


def save(name: str, text: str) -> None:
    (OUT / "artifacts").mkdir(exist_ok=True)
    (OUT / "artifacts" / name).write_text(text, encoding="utf-8")


def main() -> int:
    only = set(sys.argv[1:])  # optional: restrict to arms, e.g. `control arm_b`
    results = []
    for component, (task_dir, module, hidden) in TASKS.items():
        task = next(t for t in BENCHMARK_TASKS if t.component_name == component)
        contract = QATestArchitect().extract_specification_contract(
            directive=task.directive, component_name=component, module_name=module)
        d = SRC / task_dir
        attempt0 = (d / "attempt_0_initial.py").read_text(encoding="utf-8")
        events = [json.loads(l) for l in (d / "attempts.jsonl").read_text().splitlines()]
        test_out = next(e for e in events if e["event"] == "public_tests" and e["attempt"] == 0)["output_tail"].strip()
        tests = (d / "public_tests_at_attempt_0.py").read_text(encoding="utf-8")
        baseline = score(module, hidden, attempt0, attempt0, tests)
        results.append({"task": component, "arm": "baseline_attempt0", "seed": None, **baseline})
        print(json.dumps(results[-1]), flush=True)

        ctl_prompt, ctl_codes = control_prompt(task, contract, attempt0, test_out, tests)
        save(f"{component}_control_prompt.txt", ctl_prompt)
        b_prompt, b_meta = arm_b_prompt(task, attempt0, test_out, tests)
        save(f"{component}_arm_b_prompt.txt", b_prompt)
        dx_prompt = diagnose_prompt(task, attempt0, test_out, tests)
        save(f"{component}_arm_a_diagnose_prompt.txt", dx_prompt)

        for seed in SEEDS:
            tag = f"{component}_s{seed}"
            if not only or "control" in only:
                raw, meta = generate(ctl_prompt, seed)
                code = extract_code(raw)
                save(f"{tag}_control_raw.txt", raw)
                save(f"{tag}_control_module.py", code)
                results.append({"task": component, "arm": "control", "seed": seed, "diagnosis_codes": ctl_codes,
                                "calls": [meta], **score(module, hidden, attempt0, code, tests)})
                print(json.dumps(results[-1]), flush=True)

            if not only or "arm_a" in only:
                dx_raw, dx_meta = generate(dx_prompt, seed)
                save(f"{tag}_arm_a_diagnosis_raw.txt", dx_raw)
                a_prompt = ctl_prompt.replace(
                    "\n\nPUBLIC TESTS THAT MUST PASS:",
                    f"\n\nDIAGNOSIS OF THE DEFECT (from a separate review step; apply it):\n{dx_raw.strip()}"
                    "\n\nPUBLIC TESTS THAT MUST PASS:", 1)
                save(f"{tag}_arm_a_repair_prompt.txt", a_prompt)
                raw, meta = generate(a_prompt, seed)
                code = extract_code(raw)
                save(f"{tag}_arm_a_raw.txt", raw)
                save(f"{tag}_arm_a_module.py", code)
                results.append({"task": component, "arm": "arm_a", "seed": seed, "diagnosis": dx_raw.strip()[:600],
                                "calls": [dx_meta, meta], **score(module, hidden, attempt0, code, tests)})
                print(json.dumps(results[-1]), flush=True)

            if not only or "arm_b" in only:
                raw, meta = generate(b_prompt, seed)
                reply = extract_block_keep_indent(raw)
                code, spliced, err = splice_methods(attempt0, component, reply)
                save(f"{tag}_arm_b_raw.txt", raw)
                save(f"{tag}_arm_b_module.py", code)
                results.append({"task": component, "arm": "arm_b", "seed": seed, **b_meta,
                                "methods_returned": spliced, "splice_error": err,
                                "calls": [meta], **score(module, hidden, attempt0, code, tests)})
                print(json.dumps(results[-1]), flush=True)

    name = "results.json" if not only else f"results_{'_'.join(sorted(only))}_rerun.json"
    (OUT / name).write_text(json.dumps(results, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
